/*
 * GPL-3.0-or-later. App-scoped identity/open bridge for SoapyRTLSDR.
 * This file is appended to the project's pinned WinUSB librtlsdr.c so it can
 * use that source's private List_Devices() and Open_Device() path verbatim.
 */
#include "soapy-stable-identity.h"

int frw_rtlsdr_get_device_key(uint32_t index, char key[69])
{
    found_device found;
    memset(&found, 0, sizeof(found));
    if (!key || List_Devices((int)index, &found) < 0 || !found.DevicePath[0])
        return -1;
    return frw_rtlsdr_key_from_path(found.DevicePath, key);
}

/* The open implementation is patched to check expected_key immediately
 * before it passes found.DevicePath to Open_Device(). This wrapper preserves
 * the public upstream API for calls made inside the Soapy module. */
int rtlsdr_open(rtlsdr_dev_t **out_dev, uint32_t index)
{
    return rtlsdr_open_expected(out_dev, index, NULL);
}

int frw_rtlsdr_open_by_key(rtlsdr_dev_t **device, const char *key)
{
    uint32_t count;
    int selected;
    char key_storage[256][69];
    const char *keys[256];
    if (!device || !key || strlen(key) != 68 || memcmp(key, "rtl:", 4) != 0)
        return -1;
    for (size_t j = 4; j < 68; ++j)
        if (!((key[j] >= '0' && key[j] <= '9') ||
              (key[j] >= 'a' && key[j] <= 'f'))) return -1;
    count = rtlsdr_get_device_count();
    if (count > 256) return -2;
    for (uint32_t i = 0; i < count; ++i) {
        if (frw_rtlsdr_get_device_key(i, key_storage[i]) != 0) return -3;
        keys[i] = key_storage[i];
    }
    selected = frw_rtlsdr_select_key(keys, count, key);
    if (selected < 0) return -4;
    if (rtlsdr_open_expected(device, (uint32_t)selected, key) != 0) return -5;
    return selected;
}
