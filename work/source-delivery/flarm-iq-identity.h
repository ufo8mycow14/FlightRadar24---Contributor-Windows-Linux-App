/* GPL-3.0-or-later. Part of the FlightRadar24 FLARM capture helper. */
#ifndef FRW_FLARM_IQ_IDENTITY_H
#define FRW_FLARM_IQ_IDENTITY_H

#include <stddef.h>
#include <stdint.h>

int frw_rtlsdr_get_device_identity(uint32_t index, uint16_t *vid,
                                   uint16_t *pid, char *path,
                                   size_t path_capacity);

#endif
