/*
 * Receive-only FLARM legacy 2-FSK/Manchester demodulator.
 *
 * The framing constants follow the pinned SoftRF Legacy radio descriptor:
 * 100 kchip/s RadioLib FSK stream (the pinned backend expands Manchester
 * before writing), 50 kHz deviation, 1-byte 0x55 preamble, Manchester sync
 * F5 31 FA B6 (on-air chips 55 99 A5 A9 55 66 65 96), then 24 payload and
 * 2 CCITT-FALSE CRC bytes. No transmission or network code is present.
 *
 * Copyright (C) 2026. GPL-3.0-or-later; see project LICENSE and
 * docs/FLARM-INTEGRATION.md for upstream attribution.
 */
#include "flarm_dsp.h"

#include <limits.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#define FLARM_RATE 1000000U
#define MIN_CENTER 917000000U
#define MAX_CENTER 926200000U
#define CHANNEL_STEP 400000U
#define CHANNELS 24U
#define CHIP_SAMPLES 10U
#define FRAME_CHIPS (64U + 26U * 16U)
#define MAX_FRAMES 64U

/* SoftRF Legacy.h, in transmission order (MSB first). */
#define SYNC_WORD UINT64_C(0x5599a5a955666596)

static uint16_t crc16_ccitt_false(const uint8_t *data, size_t length)
{
    uint16_t crc = 0xFFFFU;
    for (size_t i = 0; i < length; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (unsigned b = 0; b < 8; ++b)
            crc = (uint16_t)((crc & 0x8000U) ? (crc << 1) ^ 0x1021U : crc << 1);
    }
    return crc;
}

/* RTL-SDR gives unsigned offset-binary I/Q. Sign of adjacent complex
 * cross-product is a discriminator for +/-50 kHz; int32 avoids atan2 cost. */
static int discriminator(const uint8_t *iq, uint32_t a, uint32_t b)
{
    int32_t i0 = (int32_t)iq[2U * a] - 127;
    int32_t q0 = (int32_t)iq[2U * a + 1U] - 127;
    int32_t i1 = (int32_t)iq[2U * b] - 127;
    int32_t q1 = (int32_t)iq[2U * b + 1U] - 127;
    int32_t cross = i0 * q1 - q0 * i1;
    return (cross > 0) - (cross < 0);
}

/* A chip with no majority counts as an error for either polarity. */
static int matches_sync(uint64_t differences)
{
    differences &= differences - 1;
    return (differences & (differences - 1)) == 0;
}

static int payload_and_crc(const int8_t *votes, uint32_t at, int polarity,
                           uint8_t payload[24])
{
    uint8_t wire[26];
    memset(wire, 0, sizeof(wire));
    for (unsigned b = 0; b < 26U * 8U; ++b) {
        int first = votes[at] * polarity;
        int second = votes[at + CHIP_SAMPLES] * polarity;
        if (!first || second != -first) return 0;
        /* The RadioLib backend expands each original bit to 10 (0) or 01 (1).
         * Account for physical FSK sign ONCE, using the preceding sync word. */
        int value = first < 0;
        wire[b >> 3] |= (uint8_t)(value << (7U - (b & 7U)));
        at += 2U * CHIP_SAMPLES;
    }

    /* Legacy CCITT-FALSE uses the low 24 bits of the F5 31 FA B6 sync
     * residue as the protocol prefix (verified against the pinned receiver). */
    uint8_t crc_input[27];
    crc_input[0] = 0x31; crc_input[1] = 0xFA; crc_input[2] = 0xB6;
    memcpy(crc_input + 3, wire, 24);
    uint16_t expected = crc16_ccitt_false(crc_input, sizeof(crc_input));
    uint16_t received = (uint16_t)((uint16_t)wire[24] << 8) | wire[25];
    if (expected != received) return 0;
    memcpy(payload, wire, 24);
    return 1;
}

static int is_duplicate(const uint32_t *positions, unsigned n, uint32_t p)
{
    for (unsigned i = 0; i < n; ++i)
        if ((positions[i] > p ? positions[i] - p : p - positions[i]) <= CHIP_SAMPLES) return 1;
    return 0;
}

int frw_flarm_dsp_process(const uint8_t *iq_u8, uint32_t complex_samples,
    uint32_t sample_rate_hz, uint32_t center_hz,
    uint64_t capture_start_utc_us,
    frw_flarm_frame_callback callback, void *context)
{
    if (!iq_u8 || !callback || sample_rate_hz != FLARM_RATE ||
        complex_samples < 1000U || complex_samples > 2000000U ||
        center_hz < MIN_CENTER || center_hz > MAX_CENTER ||
        !capture_start_utc_us) return 1;

    unsigned channel = (center_hz - MIN_CENTER + CHANNEL_STEP / 2U) / CHANNEL_STEP;
    if (channel >= CHANNELS ||
        MIN_CENTER + channel * CHANNEL_STEP != center_hz) return 1;

    /* Sliding ten-sample discriminator votes serve all chip alignments.
     * Store only the sign. The delay ring avoids recalculating IQ products. */
    int8_t *votes = (int8_t *)malloc(complex_samples);
    if (!votes) return 1;
    int ring[CHIP_SAMPLES] = {0};
    int sum = 0;
    for (uint32_t i = 1; i < complex_samples; ++i) {
        unsigned slot = i % CHIP_SAMPLES;
        int current = discriminator(iq_u8, i - 1, i);
        sum += current - ring[slot];
        ring[slot] = current;
        if (i >= CHIP_SAMPLES)
            votes[i - CHIP_SAMPLES] = (int8_t)((sum > 0) - (sum < 0));
    }

    uint32_t emitted[MAX_FRAMES];
    unsigned emitted_count = 0;
    /* Both capture windows begin in the same UTC second as their hop.
     * A slot-1 capture can continue past the next UTC second. */
    unsigned start_ms = (unsigned)((capture_start_utc_us / 1000U) % 1000U);
    uint8_t slot = (uint8_t)(start_ms >= 800U || start_ms < 400U);
    for (uint32_t phase = 0; phase < CHIP_SAMPLES; ++phase) {
        uint64_t bits = 0, erasures = 0;
        for (uint32_t i = phase; i + (1U + FRAME_CHIPS - 64U) * CHIP_SAMPLES < complex_samples;
             i += CHIP_SAMPLES) {
            bits = (bits << 1) | (votes[i] > 0);
            erasures = (erasures << 1) | (votes[i] == 0);
            if (i < phase + 63U * CHIP_SAMPLES) continue;
            uint64_t differences = bits ^ SYNC_WORD;
            int polarity;
            if (matches_sync(differences | erasures)) polarity = 1;
            else if (matches_sync(~differences | erasures)) polarity = -1;
            else continue;
            uint32_t sync_start = i - 63U * CHIP_SAMPLES;
            if (is_duplicate(emitted, emitted_count, sync_start)) continue;
            uint8_t payload[24];
            if (!payload_and_crc(votes, i + CHIP_SAMPLES, polarity, payload)) continue;
            /* RadioLib configures an eight-chip hardware preamble. Sync+CRC
             * suffice even when capture starts partway through that preamble. */
            uint32_t sample_offset = sync_start >= 8U * CHIP_SAMPLES ?
                                     sync_start - 8U * CHIP_SAMPLES : 0;
            uint64_t rx_us = capture_start_utc_us + sample_offset;
            if (callback(context, rx_us, center_hz, (uint8_t)channel, slot,
                         INT16_MAX, 1U, payload) != 0) {
                free(votes); return 1;
            }
            emitted[emitted_count++] = sync_start;
            if (emitted_count == MAX_FRAMES) { free(votes); return 0; }
        }
    }
    free(votes);
    return 0;
}
