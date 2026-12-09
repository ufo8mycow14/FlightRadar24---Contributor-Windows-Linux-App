#ifndef FRW_FLARM_DSP_H
#define FRW_FLARM_DSP_H

#include <stdint.h>

typedef int (*frw_flarm_frame_callback)(void *context, uint64_t rx_utc_us,
    uint32_t center_hz, uint8_t channel, uint8_t slot,
    int16_t quality_db_x10, uint8_t crc_status, const uint8_t payload[24]);

/* Decode one unsigned, interleaved RTL-SDR IQ capture (I,Q bytes). */
int frw_flarm_dsp_process(const uint8_t *iq_u8, uint32_t complex_samples,
    uint32_t sample_rate_hz, uint32_t center_hz,
    uint64_t capture_start_utc_us,
    frw_flarm_frame_callback callback, void *context);

#endif
