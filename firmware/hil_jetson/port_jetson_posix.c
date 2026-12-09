/**
 * @file port_jetson_posix.c
 * @brief POSIX / Jetson Nano (aarch64) Non-Blocking UART, Stream Resync & Silent Siren HAL
 */

#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif

#include "port_jetson_posix.h"

#include <stdio.h>
#include <string.h>
#include <time.h>

#ifndef _WIN32
#include <errno.h>
#include <fcntl.h>
#include <sys/resource.h>
#include <sys/select.h>
#include <termios.h>
#include <unistd.h>
#else
#include <windows.h>
#endif

/* ==================== 36-Byte LE LoRa Stream Resync Parser ==================== */
void lora_stream_parser_init(lora_stream_parser_t *p) {
    if (p == NULL) {
        return;
    }
    memset(p, 0, sizeof(lora_stream_parser_t));
}

bool lora_stream_parser_feed(lora_stream_parser_t *p,
                             const uint8_t *in_bytes,
                             size_t in_len,
                             xf_lora_uplink_frame_t *out_frame) {
    if (p == NULL || out_frame == NULL) {
        return false;
    }

    if (in_bytes != NULL && in_len > 0U) {
        if (in_len >= LORA_STREAM_BUF_CAP) {
            in_bytes += (in_len - LORA_STREAM_BUF_CAP);
            in_len = LORA_STREAM_BUF_CAP;
            p->len = 0U;
        } else if (p->len + in_len > LORA_STREAM_BUF_CAP) {
            size_t drop = (p->len + in_len) - LORA_STREAM_BUF_CAP;
            memmove(p->buf, p->buf + drop, p->len - drop);
            p->len -= drop;
            p->resync_drops += (uint32_t)drop;
        }
        memcpy(p->buf + p->len, in_bytes, in_len);
        p->len += in_len;
    }

    while (p->len >= XF_UPLINK_FRAME_SIZE) {
        /* Little-endian magic 0x4658 => wire bytes [0x58, 0x46] = {'X', 'F'} */
        if (p->buf[0] != 0x58U || p->buf[1] != 0x46U) {
            size_t shift = 1U;
            while (shift < p->len && p->buf[shift] != 0x58U) {
                shift++;
            }
            memmove(p->buf, p->buf + shift, p->len - shift);
            p->len -= shift;
            p->resync_drops += (uint32_t)shift;
            continue;
        }

        if (xf_decode_uplink_le36(p->buf, out_frame)) {
            memmove(p->buf, p->buf + XF_UPLINK_FRAME_SIZE, p->len - XF_UPLINK_FRAME_SIZE);
            p->len -= XF_UPLINK_FRAME_SIZE;
            p->valid_frames++;
            return true;
        }

        /* Magic matched by chance or RF bit-flip corrupted CRC16 -> slide 1 byte and resync */
        p->crc_failures++;
        memmove(p->buf, p->buf + 1U, p->len - 1U);
        p->len -= 1U;
    }

    return false;
}

/* ==================== E840-TTL Incoming JSON Object Framer ==================== */
void cell_json_framer_init(cell_json_framer_t *f) {
    if (f == NULL) {
        return;
    }
    memset(f, 0, sizeof(cell_json_framer_t));
}

bool cell_json_framer_feed(cell_json_framer_t *f,
                           const uint8_t *in_bytes,
                           size_t in_len,
                           char *out_json,
                           size_t out_cap) {
    if (f == NULL || out_json == NULL || out_cap < 16U) {
        return false;
    }

    if (in_bytes != NULL && in_len > 0U) {
        for (size_t i = 0U; i < in_len; ++i) {
            if (f->len + 1U >= CELL_LINE_BUF_CAP) {
                /* Discard oldest half on runaway garbage */
                size_t keep = CELL_LINE_BUF_CAP / 2U;
                memmove(f->buf, f->buf + (f->len - keep), keep);
                f->len = keep;
            }
            f->buf[f->len++] = (char)in_bytes[i];
        }
        f->buf[f->len] = '\0';
    }

    /* Scan for balanced `{ ... }` JSON object (immune to missing \r\n from MQTT transparent DTU) */
    size_t start = 0U;
    bool   found_open = false;
    int    depth = 0;
    for (size_t i = 0U; i < f->len; ++i) {
        char c = f->buf[i];
        if (!found_open) {
            if (c == '{') {
                found_open = true;
                start = i;
                depth = 1;
            }
        } else {
            if (c == '{') {
                depth++;
            } else if (c == '}') {
                depth--;
                if (depth == 0) {
                    size_t obj_len = (i - start) + 1U;
                    size_t copy_len = (obj_len < out_cap - 1U) ? obj_len : (out_cap - 1U);
                    memcpy(out_json, f->buf + start, copy_len);
                    out_json[copy_len] = '\0';

                    size_t remain = f->len - (i + 1U);
                    if (remain > 0U) {
                        memmove(f->buf, f->buf + i + 1U, remain);
                    }
                    f->len = remain;
                    f->buf[f->len] = '\0';
                    return true;
                }
            }
        }
    }

    /* Trim leading noise before first '{' */
    if (!found_open && f->len > 0U) {
        f->len = 0U;
        f->buf[0] = '\0';
    } else if (found_open && start > 0U) {
        memmove(f->buf, f->buf + start, f->len - start);
        f->len -= start;
        f->buf[f->len] = '\0';
    }

    return false;
}

/* ==================== Platform Monotonic Clock, Siren & Diagnostics ==================== */
uint64_t jetson_monotonic_us(void) {
#ifndef _WIN32
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000L);
#else
    static LARGE_INTEGER freq;
    LARGE_INTEGER now;
    if (freq.QuadPart == 0) {
        QueryPerformanceFrequency(&freq);
    }
    QueryPerformanceCounter(&now);
    return (uint64_t)((now.QuadPart * 1000000ULL) / (uint64_t)freq.QuadPart);
#endif
}

uint64_t jetson_monotonic_ms(void) {
    return jetson_monotonic_us() / 1000ULL;
}

uint32_t jetson_utc_epoch_s(uint32_t *out_sub_ms) {
#ifndef _WIN32
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    if (out_sub_ms != NULL) {
        *out_sub_ms = (uint32_t)(ts.tv_nsec / 1000000L);
    }
    return (uint32_t)ts.tv_sec;
#else
    FILETIME ft;
    ULARGE_INTEGER ui;
    GetSystemTimeAsFileTime(&ft);
    ui.LowPart  = ft.dwLowDateTime;
    ui.HighPart = ft.dwHighDateTime;
    uint64_t ms = (ui.QuadPart - 116444736000000000ULL) / 10000ULL;
    if (out_sub_ms != NULL) {
        *out_sub_ms = (uint32_t)(ms % 1000ULL);
    }
    return (uint32_t)(ms / 1000ULL);
#endif
}

void jetson_set_local_siren(bool active, const char *reason, const char *state_file, int gpio_num) {
    uint32_t sub_ms = 0U;
    uint32_t ep_s   = jetson_utc_epoch_s(&sub_ms);
    const char *msg = (reason != NULL) ? reason : "NONE";

    if (active) {
        fprintf(stderr,
                "\n\033[1;41;37m[LOCAL 120dB SIREN FIRED @ %lu.%03lu]\033[0m %s\n\n",
                (unsigned long)ep_s, (unsigned long)sub_ms, msg);
    } else {
        fprintf(stderr,
                "[LOCAL SIREN CLEARED @ %lu.%03lu] %s\n",
                (unsigned long)ep_s, (unsigned long)sub_ms, msg);
    }
    fflush(stderr);

    if (state_file != NULL && state_file[0] != '\0') {
        FILE *fp = fopen(state_file, "wb");
        if (fp != NULL) {
            fprintf(fp,
                    "{\"siren_active\":%s,\"epoch_s\":%lu,\"sub_ms\":%lu,\"reason\":\"%s\"}\n",
                    active ? "true" : "false",
                    (unsigned long)ep_s,
                    (unsigned long)sub_ms,
                    msg);
            fclose(fp);
        }
    }

#ifndef _WIN32
    if (gpio_num >= 0) {
        char path[96];
        snprintf(path, sizeof(path), "/sys/class/gpio/gpio%d/value", gpio_num);
        FILE *gfp = fopen(path, "wb");
        if (gfp != NULL) {
            fputs(active ? "1" : "0", gfp);
            fclose(gfp);
        }
    }
#else
    (void)gpio_num;
#endif
}

bool jetson_nvm_save_snapshot(const char *path, const void *data, size_t len) {
    if (path == NULL || data == NULL || len == 0U) {
        return false;
    }
    FILE *fp = fopen(path, "wb");
    if (fp == NULL) {
        return false;
    }
    size_t n = fwrite(data, 1U, len, fp);
    fclose(fp);
    return (n == len);
}

long jetson_peak_rss_kb(void) {
#ifndef _WIN32
    struct rusage ru;
    if (getrusage(RUSAGE_SELF, &ru) == 0) {
        return ru.ru_maxrss; /* Linux reports kilobytes */
    }
#endif
    return 0L;
}

#ifndef _WIN32
static speed_t map_baud_rate(uint32_t baud) {
    switch (baud) {
        case 9600U:   return B9600;
        case 19200U:  return B19200;
        case 38400U:  return B38400;
        case 57600U:  return B57600;
        case 115200U: return B115200;
        case 230400U: return B230400;
        default:      return B9600;
    }
}

int jetson_uart_open(const char *dev_path, uint32_t baud_rate) {
    if (dev_path == NULL || dev_path[0] == '\0') {
        return -1;
    }
    int fd = open(dev_path, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd < 0) {
        fprintf(stderr, "[UART ERR] Failed to open %s: %s\n", dev_path, strerror(errno));
        return -1;
    }

    struct termios tio;
    memset(&tio, 0, sizeof(tio));
    if (tcgetattr(fd, &tio) != 0) {
        close(fd);
        return -1;
    }

    speed_t spd = map_baud_rate(baud_rate);
    cfsetispeed(&tio, spd);
    cfsetospeed(&tio, spd);

    /* Raw 8N1, no HW/SW flow control, no echo or CR/LF translation */
    tio.c_iflag &= (tcflag_t)~(IGNBRK | BRKINT | PARMRK | ISTRIP | INLCR | IGNCR | ICRNL | IXON | IXOFF | IXANY);
    tio.c_oflag &= (tcflag_t)~OPOST;
    tio.c_lflag &= (tcflag_t)~(ECHO | ECHONL | ICANON | ISIG | IEXTEN);
    tio.c_cflag &= (tcflag_t)~(CSIZE | PARENB | CSTOPB);
    tio.c_cflag |= (CS8 | CREAD | CLOCAL);
    tio.c_cc[VMIN]  = 0;
    tio.c_cc[VTIME] = 0;

    tcflush(fd, TCIOFLUSH);
    if (tcsetattr(fd, TCSANOW, &tio) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

void jetson_uart_close(int fd) {
    if (fd >= 0) {
        close(fd);
    }
}

ssize_t jetson_uart_read_nb(int fd, uint8_t *buf, size_t cap) {
    if (fd < 0 || buf == NULL || cap == 0U) {
        return 0;
    }
    ssize_t n = read(fd, buf, cap);
    if (n < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) {
            return 0;
        }
        return -1;
    }
    return n;
}

bool jetson_uart_write_all(int fd, const uint8_t *buf, size_t len) {
    if (fd < 0 || buf == NULL || len == 0U) {
        return false;
    }
    size_t sent = 0U;
    uint64_t deadline = jetson_monotonic_ms() + 1500ULL;
    while (sent < len) {
        ssize_t n = write(fd, buf + sent, len - sent);
        if (n > 0) {
            sent += (size_t)n;
        } else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
            if (jetson_monotonic_ms() > deadline) {
                return false;
            }
            struct timespec slp = {0, 2000000L}; /* 2 ms */
            nanosleep(&slp, NULL);
        } else {
            return false;
        }
    }
    return true;
}
#endif
