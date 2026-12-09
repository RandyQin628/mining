/**
 * @file port_jetson_posix.h
 * @brief POSIX / NVIDIA Jetson Nano (aarch64 Ubuntu 18.04+) HAL & 36B Stream-Resync Parser
 *
 * Pure ANSI C99 + POSIX.1-2008 (`termios`, `clock_gettime`, `select`).
 * Zero dynamic allocation (`malloc`/`free`).
 */

#ifndef XF_PORT_JETSON_POSIX_H
#define XF_PORT_JETSON_POSIX_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#ifndef _WIN32
#include <sys/types.h>
#endif
#include "../protocol/lora_frame_protocol.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ==================== 36-Byte LoRa Binary Stream Resynchronizer ==================== */
#define LORA_STREAM_BUF_CAP 256U

typedef struct {
    uint8_t  buf[LORA_STREAM_BUF_CAP];
    size_t   len;
    uint32_t valid_frames;
    uint32_t crc_failures;
    uint32_t resync_drops;
} lora_stream_parser_t;

void lora_stream_parser_init(lora_stream_parser_t *p);

/**
 * @brief Append raw UART bytes and attempt to extract one CRC16-verified 36-byte V1.1 frame.
 *        Call repeatedly (with `in_len = 0`) until it returns false to drain multiple queued frames.
 */
bool lora_stream_parser_feed(lora_stream_parser_t *p,
                             const uint8_t *in_bytes,
                             size_t in_len,
                             xf_lora_uplink_frame_t *out_frame);

/* ==================== Line/JSON-Object Extractor for 4G E840-TTL RX ==================== */
#define CELL_LINE_BUF_CAP 512U

typedef struct {
    char   buf[CELL_LINE_BUF_CAP];
    size_t len;
} cell_json_framer_t;

void cell_json_framer_init(cell_json_framer_t *f);

/**
 * @brief Feed incoming E840-TTL UART bytes; emits one complete `{...}` JSON object into `out_json`.
 */
bool cell_json_framer_feed(cell_json_framer_t *f,
                           const uint8_t *in_bytes,
                           size_t in_len,
                           char *out_json,
                           size_t out_cap);

/* ==================== Platform Time, Siren Indicator & UART Primitives ==================== */
uint64_t jetson_monotonic_ms(void);
uint64_t jetson_monotonic_us(void);
uint32_t jetson_utc_epoch_s(uint32_t *out_sub_ms);

void jetson_set_local_siren(bool active, const char *reason, const char *state_file, int gpio_num);
bool jetson_nvm_save_snapshot(const char *path, const void *data, size_t len);
long jetson_peak_rss_kb(void);

#ifndef _WIN32
int     jetson_uart_open(const char *dev_path, uint32_t baud_rate);
void    jetson_uart_close(int fd);
ssize_t jetson_uart_read_nb(int fd, uint8_t *buf, size_t cap);
bool    jetson_uart_write_all(int fd, const uint8_t *buf, size_t len);
#endif

#ifdef __cplusplus
}
#endif

#endif /* XF_PORT_JETSON_POSIX_H */
