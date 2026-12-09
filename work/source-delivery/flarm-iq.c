/*
 * Capture timestamped RTL-SDR IQ for the local FLARM receiver.
 * Copyright (C) 2026 Kieran O'Rourke
 * Licensed under GPL-3.0-or-later. See the project LICENSE file.
 *
 * This helper uses the Windows-native RTL-SDR implementation shipped with
 * the project's Dump1090 source. Input requests use two little-endian uint32
 * fields: centre frequency in Hz and number of complex samples. Each request
 * produces one FIQ1 header and exactly two unsigned bytes per complex sample.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <fcntl.h>
#include <io.h>
#include <sys/stat.h>
#include <wincrypt.h>

#include "rtl-sdr.h"
#include "flarm-iq-identity.h"

#ifdef FRW_FLARM_DSP
#include "flarm_dsp.h"
#endif

#define FLARM_SAMPLE_RATE 1000000U
#define FLARM_MIN_CENTER_HZ 916500000U
#define FLARM_MAX_CENTER_HZ 927000000U
#define MAX_COMPLEX_SAMPLES 2000000U

typedef struct {
    uint32_t center_hz;
    uint32_t complex_samples;
} request_t;

typedef struct {
    char magic[4];
    uint32_t center_hz;
    uint64_t capture_utc_us;
    uint32_t sample_rate;
    uint32_t data_length;
} fiq1_header_t;

#ifdef FRW_FLARM_DSP
static int emit_decoded_frame(void *context, uint64_t rx_utc_us,
                              uint32_t center_hz, uint8_t channel,
                              uint8_t slot, int16_t quality_db_x10,
                              uint8_t crc_status, const uint8_t payload[24])
{
    uint8_t record[45];
    (void)context;
    record[0] = 'F'; record[1] = 'L'; record[2] = 'R'; record[3] = '1';
    for (unsigned i = 0; i < 8; ++i)
        record[4 + i] = (uint8_t)(rx_utc_us >> (i * 8));
    for (unsigned i = 0; i < 4; ++i)
        record[12 + i] = (uint8_t)(center_hz >> (i * 8));
    record[16] = channel;
    record[17] = slot;
    record[18] = (uint8_t)quality_db_x10;
    record[19] = (uint8_t)((uint16_t)quality_db_x10 >> 8);
    record[20] = crc_status;
    memcpy(record + 21, payload, 24);
    if (fwrite(record, 1, sizeof(record), stdout) != sizeof(record))
        return 1;
    return 0;
}
#endif

static void report(const char *message)
{
    fprintf(stderr, "flarm-iq: %s\n", message);
    fflush(stderr);
}

static int parse_index(const char *value, uint32_t *index)
{
    char *end = NULL;
    unsigned long parsed;
    if (!value || !*value || *value == '-') return 0;
    parsed = strtoul(value, &end, 10);
    if (!end || *end || parsed > UINT32_MAX) return 0;
    *index = (uint32_t)parsed;
    return 1;
}

static int parse_primary_index(const char *value, uint32_t *index)
{
    if (value && strcmp(value, "-1") == 0) {
        *index = UINT32_MAX;
        return 1;
    }
    return parse_index(value, index);
}

static int parse_uint64(const char *value, uint64_t *number)
{
    char *end = NULL;
    unsigned long long parsed;
    if (!value || !*value || *value == '-') return 0;
    parsed = _strtoui64(value, &end, 10);
    if (!end || *end) return 0;
    *number = (uint64_t)parsed;
    return 1;
}

static int valid_device_key(const char *key)
{
    if (!key || strlen(key) != 68 || memcmp(key, "rtl:", 4) != 0) return 0;
    for (size_t i = 4; i < 68; ++i) {
        if (!((key[i] >= '0' && key[i] <= '9') ||
              (key[i] >= 'a' && key[i] <= 'f'))) return 0;
    }
    return 1;
}

static int device_key_at(uint32_t index, char key[69], uint16_t *vid, uint16_t *pid)
{
    HCRYPTPROV provider = 0;
    HCRYPTHASH hash = 0;
    BYTE digest[32];
    DWORD digest_length = sizeof(digest);
    char path[256];
    int result = 0;

    if (frw_rtlsdr_get_device_identity(index, vid, pid, path, sizeof(path)) != 0)
        return 0;
    if (!CryptAcquireContextA(&provider, NULL, NULL, PROV_RSA_AES,
                              CRYPT_VERIFYCONTEXT | CRYPT_SILENT)) goto cleanup;
    if (!CryptCreateHash(provider, CALG_SHA_256, 0, 0, &hash)) goto cleanup;
    if (!CryptHashData(hash, (const BYTE *)path, (DWORD)strlen(path), 0)) goto cleanup;
    if (!CryptGetHashParam(hash, HP_HASHVAL, digest, &digest_length, 0) ||
        digest_length != sizeof(digest)) goto cleanup;
    memcpy(key, "rtl:", 4);
    for (size_t i = 0; i < sizeof(digest); ++i)
        snprintf(key + 4 + i * 2, 3, "%02x", digest[i]);
    result = 1;

cleanup:
    if (hash) CryptDestroyHash(hash);
    if (provider) CryptReleaseContext(provider, 0);
    return result;
}

static int read_request(request_t *request)
{
    uint8_t bytes[8];
    size_t received = fread(bytes, 1, sizeof(bytes), stdin);
    if (received == 0 && feof(stdin)) return 0;
    if (received != sizeof(bytes)) {
        report("incomplete request; expected 8 bytes.");
        return -1;
    }
    request->center_hz = (uint32_t)bytes[0] |
        ((uint32_t)bytes[1] << 8) | ((uint32_t)bytes[2] << 16) |
        ((uint32_t)bytes[3] << 24);
    request->complex_samples = (uint32_t)bytes[4] |
        ((uint32_t)bytes[5] << 8) | ((uint32_t)bytes[6] << 16) |
        ((uint32_t)bytes[7] << 24);
    return 1;
}

static int validate_device_selection(uint32_t index, uint32_t primary_index,
                                     const char *expected_key,
                                     const char *expected_serial,
                                     const char *primary_key)
{
    uint32_t count = rtlsdr_get_device_count();
    char key[69];
    char serial[256] = "";
    uint16_t vid = 0, pid = 0;

    if (primary_index != UINT32_MAX && primary_index >= count) {
        report("primary receiver index is not present in the RTL-SDR inventory.");
        return 0;
    }
    if (index >= count || index == primary_index) {
        report("selected FLARM tuner index is missing or matches the primary receiver.");
        return 0;
    }
    if (!device_key_at(index, key, &vid, &pid) || strcmp(key, expected_key) != 0) {
        report("selected tuner USB path no longer matches its saved device key.");
        return 0;
    }
    if (primary_key && *primary_key) {
        char active_key[69];
        uint16_t active_vid = 0, active_pid = 0;
        if (!device_key_at(primary_index, active_key, &active_vid, &active_pid)) {
            report("could not confirm the primary USB device path.");
            return 0;
        }
        if (strcmp(active_key, primary_key) != 0) {
            report("the primary USB device path changed since it was saved.");
            return 0;
        }
        if (strcmp(active_key, expected_key) == 0) {
            report("the selected FLARM tuner matches the primary USB device path.");
            return 0;
        }
    }
    if (!expected_serial || !*expected_serial) {
        for (uint32_t i = 0; i < count; ++i) {
            char other_key[69];
            uint16_t other_vid = 0, other_pid = 0;
            if (i == primary_index || i == index) continue;
            if (!device_key_at(i, other_key, &other_vid, &other_pid)) {
                report("could not uniquely identify every secondary RTL-SDR device.");
                return 0;
            }
            if (strcmp(other_key, expected_key) == 0) {
                report("selected FLARM tuner USB path is ambiguous.");
                return 0;
            }
        }
        return 1;
    }
    if (rtlsdr_get_device_usb_strings(index, NULL, NULL, serial) != 0 ||
        strcmp(serial, expected_serial) != 0) {
        report("selected RTL-SDR serial no longer matches its saved device identity.");
        return 0;
    }
    uint32_t matches = 1;
    for (uint32_t i = 0; i < count; ++i) {
        char other_serial[256] = "";
        if (i == primary_index || i == index) continue;
        if (rtlsdr_get_device_usb_strings(i, NULL, NULL, other_serial) != 0) {
            report("could not verify serial uniqueness across secondary RTL-SDR devices.");
            return 0;
        }
        if (strcmp(other_serial, expected_serial) == 0) ++matches;
    }
    if (matches != 1) {
        report("selected RTL-SDR serial is ambiguous among secondary devices.");
        return 0;
    }
    return 1;
}

static uint64_t utc_microseconds(void)
{
    FILETIME file_time;
    ULARGE_INTEGER value;
    GetSystemTimeAsFileTime(&file_time);
    value.LowPart = file_time.dwLowDateTime;
    value.HighPart = file_time.dwHighDateTime;
    /* FILETIME uses 100 ns intervals since 1601-01-01. */
    return (value.QuadPart - UINT64_C(116444736000000000)) / 10U;
}

static int list_devices(uint32_t primary_index, const uint32_t *skip_indices,
                        size_t skip_count)
{
    uint32_t count = rtlsdr_get_device_count();
    for (uint32_t i = 0; i < count; ++i) {
        char manufacturer[256] = "";
        char product[256] = "";
        char label[256] = "";
        char serial[256] = "";
        char key[69];
        uint16_t vid = 0, pid = 0;
        int skip_serial = i == primary_index;
        for (size_t n = 0; n < skip_count; ++n)
            if (i == skip_indices[n]) skip_serial = 1;
        if (!device_key_at(i, key, &vid, &pid)) {
            report("could not read the RTL-SDR USB interface path.");
            return 1;
        }
        const char *device_name = rtlsdr_get_device_name(i);
        if (device_name) snprintf(label, sizeof(label), "%s", device_name);
        if (skip_serial) {
            /* Do not query USB descriptors for a potentially active primary. */
            snprintf(product, sizeof(product), "%s", label);
        } else if (rtlsdr_get_device_usb_strings(i, manufacturer, product, serial) != 0) {
            manufacturer[0] = product[0] = serial[0] = '\0';
            snprintf(product, sizeof(product), "%s", label);
        }
        char *fields[] = {manufacturer, product, serial};
        for (size_t n = 0; n < sizeof(fields) / sizeof(fields[0]); ++n)
            for (char *field = fields[n]; *field; ++field)
                if ((unsigned char)*field < 32) *field = ' ';
        printf("%u\t%s\t%s\t%04X:%04X\t%s\t%s\n",
               i, manufacturer, product, vid, pid, serial, key);
    }
    return fflush(stdout) == 0 ? 0 : 1;
}

#ifdef FRW_FLARM_DSP
static int emit_capture_end(uint64_t capture_start_utc_us)
{
    uint8_t record[12] = {'E', 'N', 'D', '1'};
    for (unsigned i = 0; i < 8; ++i)
        record[4 + i] = (uint8_t)(capture_start_utc_us >> (i * 8));
    return fwrite(record, 1, sizeof(record), stdout) == sizeof(record) &&
           fflush(stdout) == 0 ? 0 : 1;
}

static int replay_iq(const char *path, uint32_t center_hz,
                     uint64_t capture_start_utc_us, uint32_t sample_rate)
{
    char full_path[MAX_PATH];
    char volume_path[MAX_PATH];
    DWORD attributes;
    uint64_t file_bytes;
    uint32_t complex_samples;
    uint8_t *iq = NULL;
    FILE *input = NULL;
    LARGE_INTEGER size;
    int result = 1;

    if (!path || !*path || (path[0] == '\\' && path[1] == '\\') ||
        center_hz < FLARM_MIN_CENTER_HZ || center_hz > FLARM_MAX_CENTER_HZ ||
        capture_start_utc_us == 0 || sample_rate != FLARM_SAMPLE_RATE) {
        report("replay requires a local IQ file, supported centre frequency, UTC timestamp and 1 Msps.");
        return 2;
    }
    if (!GetFullPathNameA(path, MAX_PATH, full_path, NULL) ||
        !GetVolumePathNameA(full_path, volume_path, MAX_PATH) ||
        GetDriveTypeA(volume_path) == DRIVE_REMOTE) {
        report("replay path must be on a local drive.");
        return 2;
    }
    attributes = GetFileAttributesA(full_path);
    if (attributes == INVALID_FILE_ATTRIBUTES ||
        (attributes & FILE_ATTRIBUTE_DIRECTORY)) {
        report("replay path must name a readable IQ file.");
        return 2;
    }
    input = fopen(full_path, "rb");
    if (!input || _fseeki64(input, 0, SEEK_END) != 0 ||
        (size.QuadPart = _ftelli64(input)) < 0 ||
        _fseeki64(input, 0, SEEK_SET) != 0) {
        report("could not size or open the replay IQ file.");
        goto cleanup;
    }
    file_bytes = (uint64_t)size.QuadPart;
    if (file_bytes == 0 || (file_bytes & 1U) != 0 ||
        file_bytes > (uint64_t)MAX_COMPLEX_SAMPLES * 2U) {
        report("replay IQ file must contain an even, bounded number of sample bytes.");
        goto cleanup;
    }
    complex_samples = (uint32_t)(file_bytes / 2U);
    iq = (uint8_t *)malloc((size_t)file_bytes);
    if (!iq || fread(iq, 1, (size_t)file_bytes, input) != (size_t)file_bytes) {
        report("could not read the complete replay IQ file.");
        goto cleanup;
    }
    if (fgetc(input) != EOF) {
        report("replay IQ file changed while it was being read.");
        goto cleanup;
    }
    if (frw_flarm_dsp_process(iq, complex_samples, sample_rate, center_hz,
            capture_start_utc_us, emit_decoded_frame, NULL) != 0) {
        report("FLARM signal processing failed during replay.");
        goto cleanup;
    }
    if (emit_capture_end(capture_start_utc_us) != 0) {
        report("could not write the replay capture completion marker.");
        goto cleanup;
    }
    result = 0;

cleanup:
    free(iq);
    if (input) fclose(input);
    return result;
}
#endif

int main(int argc, char **argv)
{
    uint32_t device_index = UINT32_MAX;
    uint32_t primary_index = UINT32_MAX;
    uint32_t sample_rate = 0;
    const char *serial = NULL;
    const char *primary_serial = NULL;
    const char *device_key = NULL;
    const char *primary_key = NULL;
    const char *replay_path = NULL;
    uint32_t center_hz = 0;
    uint64_t capture_start_utc_us = 0;
    int demod_binary = 0;
    int list_mode = 0;
    int replay_mode = 0;
    uint32_t skip_indices[8];
    size_t skip_count = 0;
    rtlsdr_dev_t *device = NULL;
    uint8_t *buffer = NULL;
    int exit_code = 1;

    if (_setmode(_fileno(stdin), _O_BINARY) == -1 ||
        _setmode(_fileno(stdout), _O_BINARY) == -1) {
        report("could not configure binary standard input and output.");
        return 2;
    }

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--demod-binary") == 0) {
            demod_binary = 1;
            continue;
        }
        if (strcmp(argv[i], "--list") == 0) {
            list_mode = 1;
            continue;
        }
        if (strcmp(argv[i], "--replay-iq") == 0) {
            if (i + 1 >= argc) {
                report("--replay-iq requires a file path.");
                return 2;
            }
            replay_mode = 1;
            replay_path = argv[++i];
            continue;
        }
        if (i + 1 >= argc) {
            report("each option requires a value.");
            return 2;
        }
        if (strcmp(argv[i], "--device-index") == 0) {
            if (!parse_index(argv[++i], &device_index)) {
                report("invalid device index.");
                return 2;
            }
        } else if (strcmp(argv[i], "--primary-index") == 0) {
            if (!parse_primary_index(argv[++i], &primary_index)) {
                report("invalid primary index.");
                return 2;
            }
        } else if (strcmp(argv[i], "--serial") == 0) {
            serial = argv[++i];
        } else if (strcmp(argv[i], "--primary-serial") == 0) {
            primary_serial = argv[++i];
        } else if (strcmp(argv[i], "--device-key") == 0) {
            device_key = argv[++i];
        } else if (strcmp(argv[i], "--primary-key") == 0) {
            primary_key = argv[++i];
        } else if (strcmp(argv[i], "--skip-index") == 0) {
            uint32_t skip_index;
            if (!parse_index(argv[++i], &skip_index) || skip_count >= 8) {
                report("invalid or excessive list skip index.");
                return 2;
            }
            skip_indices[skip_count++] = skip_index;
        } else if (strcmp(argv[i], "--sample-rate") == 0) {
            uint32_t requested_rate = 0;
            if (!parse_index(argv[++i], &requested_rate)) {
                report("invalid sample rate.");
                return 2;
            }
            sample_rate = requested_rate;
        } else if (strcmp(argv[i], "--center-hz") == 0) {
            if (!parse_index(argv[++i], &center_hz)) {
                report("invalid replay centre frequency.");
                return 2;
            }
        } else if (strcmp(argv[i], "--start-utc-us") == 0) {
            if (!parse_uint64(argv[++i], &capture_start_utc_us)) {
                report("invalid replay UTC timestamp.");
                return 2;
            }
        } else {
            report("unknown option.");
            return 2;
        }
    }

    if (list_mode) {
        if (serial || primary_serial || device_key || primary_key || sample_rate ||
            device_index != UINT32_MAX || demod_binary) {
            report("--list accepts --primary-index and repeated --skip-index values.");
            return 2;
        }
        return list_devices(primary_index, skip_indices, skip_count);
    }

    if (replay_mode) {
#ifdef FRW_FLARM_DSP
        if (!demod_binary || serial || device_key || primary_key || skip_count || device_index != UINT32_MAX ||
            primary_index != UINT32_MAX || !center_hz || !capture_start_utc_us) {
            report("replay requires --demod-binary, --center-hz and --start-utc-us, without tuner options.");
            return 2;
        }
        return replay_iq(replay_path, center_hz, capture_start_utc_us, sample_rate);
#else
        report("this helper build does not include the FLARM DSP module.");
        return 2;
#endif
    }

    if (skip_count || device_index == UINT32_MAX || !valid_device_key(device_key) ||
        sample_rate != FLARM_SAMPLE_RATE) {
        report("usage: flarm-iq.exe --device-index N --device-key rtl:<sha256> --primary-index P|-1 [--serial S] --sample-rate 1000000");
        return 2;
    }
    if (device_index == primary_index) {
        report("the FLARM tuner must be different from the primary receiver.");
        return 2;
    }
    if (primary_index != UINT32_MAX && primary_serial && strlen(primary_serial) > 255) {
        report("primary USB serial is too long.");
        return 2;
    }
    if (primary_index != UINT32_MAX && serial && primary_serial && *primary_serial &&
        strcmp(primary_serial, serial) == 0) {
        report("the selected secondary serial is also assigned to the primary receiver.");
        return 2;
    }
    if (serial && strlen(serial) > 255) {
        report("USB serial is too long.");
        return 2;
    }
    if (primary_serial && strlen(primary_serial) > 255) {
        report("primary USB serial is too long.");
        return 2;
    }
    if (primary_key && !valid_device_key(primary_key)) {
        report("primary USB device key has an invalid format.");
        return 2;
    }
    if (primary_key && primary_index == UINT32_MAX) {
        report("a primary USB device key requires a physical primary index.");
        return 2;
    }
    if (!validate_device_selection(device_index, primary_index, device_key,
                                   serial, primary_key)) return 3;

    if (rtlsdr_open(&device, device_index) != 0 || !device) {
        report("could not open the selected secondary RTL-SDR.");
        goto cleanup;
    }
    if (rtlsdr_set_sample_rate(device, FLARM_SAMPLE_RATE) != 0 ||
        rtlsdr_set_tuner_gain_mode(device, 0) != 0) {
        report("could not configure the selected RTL-SDR.");
        goto cleanup;
    }

    buffer = (uint8_t *)malloc((size_t)MAX_COMPLEX_SAMPLES * 2U);
    if (!buffer) {
        report("could not allocate the sample buffer.");
        goto cleanup;
    }

    for (;;) {
        request_t request;
        int request_status = read_request(&request);
        int bytes_read = 0;
        uint32_t byte_count;
        fiq1_header_t header;

        if (request_status == 0) {
            exit_code = 0;
            break;
        }
        if (request_status < 0) goto cleanup;
#ifndef FRW_FLARM_DSP
        if (demod_binary) {
            report("this helper build does not include the FLARM DSP module.");
            goto cleanup;
        }
#endif
        if (request.center_hz < FLARM_MIN_CENTER_HZ ||
            request.center_hz > FLARM_MAX_CENTER_HZ ||
            request.complex_samples == 0 ||
            request.complex_samples > MAX_COMPLEX_SAMPLES) {
            report("request frequency or sample count is outside the supported range.");
            goto cleanup;
        }

        byte_count = request.complex_samples * 2U;
        if (rtlsdr_set_center_freq(device, request.center_hz) != 0 ||
            rtlsdr_reset_buffer(device) != 0) {
            report("could not tune or reset the secondary RTL-SDR.");
            goto cleanup;
        }

        header.magic[0] = 'F'; header.magic[1] = 'I';
        header.magic[2] = 'Q'; header.magic[3] = '1';
        header.center_hz = request.center_hz;
        header.capture_utc_us = utc_microseconds();
        header.sample_rate = FLARM_SAMPLE_RATE;
        header.data_length = byte_count;

        if (rtlsdr_read_sync(device, buffer, (int)byte_count, &bytes_read) != 0 ||
            bytes_read != (int)byte_count) {
            report("the RTL-SDR returned an incomplete IQ capture.");
            goto cleanup;
        }
        if (demod_binary) {
#ifdef FRW_FLARM_DSP
            if (frw_flarm_dsp_process(buffer, request.complex_samples,
                    FLARM_SAMPLE_RATE, request.center_hz,
                    header.capture_utc_us, emit_decoded_frame, NULL) != 0) {
                report("FLARM signal processing failed.");
                goto cleanup;
            }
            {
                uint8_t capture_end[12] = {'E', 'N', 'D', '1'};
                for (unsigned i = 0; i < 8; ++i)
                    capture_end[4 + i] = (uint8_t)(header.capture_utc_us >> (i * 8));
                if (fwrite(capture_end, 1, sizeof(capture_end), stdout) != sizeof(capture_end)) {
                    report("could not write the FLARM capture completion marker.");
                    goto cleanup;
                }
            }
#endif
        } else if (fwrite(&header, sizeof(header), 1, stdout) != 1 ||
                   fwrite(buffer, 1, byte_count, stdout) != byte_count) {
            report("could not write the IQ capture to stdout.");
            goto cleanup;
        }
        if (fflush(stdout) != 0) {
            report("could not write the IQ capture to stdout.");
            goto cleanup;
        }
    }

cleanup:
    free(buffer);
    if (device) rtlsdr_close(device);
    return exit_code;
}
