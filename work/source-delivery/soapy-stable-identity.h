/* GPL-3.0-or-later. App-scoped stable RTL-SDR identity bridge. */
#ifndef FRW_SOAPY_STABLE_IDENTITY_H
#define FRW_SOAPY_STABLE_IDENTITY_H

#include <stddef.h>
#include <stdint.h>
#include "rtl-sdr.h"

#ifdef __cplusplus
extern "C" {
#endif

int frw_rtlsdr_get_device_key(uint32_t index, char key[69]);
int frw_rtlsdr_open_by_key(rtlsdr_dev_t **device, const char *key);
int frw_rtlsdr_key_from_path(const char *path, char key[69]);
int frw_rtlsdr_select_key(const char *const *keys, size_t count,
                          const char *expected_key);

#ifdef __cplusplus
}
#endif
#endif
