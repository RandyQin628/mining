/**
 * @file gw_hal_port.h
 * @brief Hardware Abstraction Layer (HAL) decoupling XF-GW08 Layer-2 C99 Core from Board Silicon
 *
 * Supported Targets with Zero Upper-Layer Code Changes:
 *   1. `port_armfly_v7.c`   : Armfly STM32-V7 (`STM32H743XIH6` + `mbedTLS` SW RSA + `E840-TTL` 4G + `QSPI W25Q256` + `BEEP`)
 *   2. `port_xf_gw08_u585.c`: Production `XF-GW08 V2.4` (`STM32U585VIT6` + Hardware `PKA` RSA-2048 + `Air780EHT` + `TPS27S100A`)
 *   3. `port_pc_hil_mock.c` : Desktop deterministic unit/HIL test harness
 */

#ifndef XF_GW_HAL_PORT_H
#define XF_GW_HAL_PORT_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include "../protocol/lora_frame_protocol.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GW_RSA2048_BLOCK_BYTES      256U

/* ==================== Unified Wired + Wireless Sensor Sample ==================== */
typedef enum {
    GW_SENSOR_SRC_LORA_NODE     = 0, /* XF-CM500 wireless 36-byte frame */
    GW_SENSOR_SRC_RS485_GNSS    = 1, /* External GNSS via isolated RS485 Ch4 (M12-5P) */
    GW_SENSOR_SRC_RS485_CRACK   = 2, /* Off-the-shelf wired RS485 draw-wire sensor (Ch1..3 M12-4P) */
    GW_SENSOR_SRC_RS485_TILT    = 3  /* Off-the-shelf wired RS485 inclinometer (Ch1..3 M12-4P) */
} gw_sensor_source_t;

typedef struct {
    gw_sensor_source_t source_type;
    uint16_t           sensor_addr;
    uint32_t           sample_epoch_s;
    uint32_t           trigger_ms_of_day;
    double             raw_disp_mm;        /* Raw displacement (GNSS 3D/H vector or crack opening) */
    double             filtered_disp_mm;   /* Post Hampel-MAD + AKF cleaned displacement */
    double             net_vel_mm_d;       /* Velocity AFTER subtracting any `BLAST_STEP` offset */
    double             tilt_deg;
    uint16_t           pga_mg;
    uint8_t            decay_ratio_pct;
    uint16_t           ms_event_cnt;
    bool               outlier_rejected;   /* True if Hampel gate replaced a satellite/EMI spike */
} gw_unified_sample_t;

/* ==================== Board-Agnostic HAL Operations Table ==================== */
typedef struct {
    /** Monotonic system millisecond tick */
    uint32_t (*get_tick_ms)(void);

    /** TCXO RTC (`SD3078` / `STM32 RTC`) UTC epoch seconds */
    uint32_t (*get_rtc_epoch_s)(void);

    /** Drive local evacuation alarm (`BEEP`+LED on Armfly V7; `TPS27S100A` 120dB horn on XF-GW08) */
    void (*set_local_siren)(bool active);

    /** Send payload to cellular uplink (`USART6 -> E840-TTL` on V7; `USART2 -> Air780EHT` on GW08) */
    bool (*cell_send_bytes)(const uint8_t *buf, size_t len);

    /** Send downlink command/ACK frame over `470-510MHz` LoRa (`E22-400T22D`) */
    bool (*lora_send_bytes)(const uint8_t *buf, size_t len);

    /** Non-volatile queue metadata persistence (`AT24C128 EEPROM` on V7; `PB85RS64 FRAM` on GW08) */
    bool (*nvm_write)(uint32_t addr, const void *data, size_t len);
    bool (*nvm_read)(uint32_t addr, void *data, size_t len);

    /**
     * @brief Abstracted RSA-2048 Public-Key Encryption / Signature for KuangAnZong [2023] No.59
     *        - Armfly V7 (`STM32H743XIH6`): Implemented via `mbedTLS` software RSA (`~18 ms` @ 480MHz)
     *        - Production `XF-GW08` (`STM32U585VIT6`): Implemented via ST Hardware `PKA` Accelerator (`~12 ms`, low energy)
     * @param pub_n_256b   256-byte big-endian RSA-2048 modulus N
     * @param pub_e        Public exponent (typically 0x010001 = 65537)
     * @param plain_in     Input plaintext block (e.g. SHA-256 digest / AES session key / Gzip chunk <= 245B PKCS#1 v1.5)
     * @param plain_len    Input length in bytes
     * @param cipher_256b  Output 256-byte RSA-2048 ciphertext block
     * @return true on success
     */
    bool (*hal_rsa_encrypt)(const uint8_t pub_n_256b[GW_RSA2048_BLOCK_BYTES],
                            uint32_t pub_e,
                            const uint8_t *plain_in,
                            size_t plain_len,
                            uint8_t cipher_256b[GW_RSA2048_BLOCK_BYTES]);
} gw_hal_ops_t;

#ifdef __cplusplus
}
#endif

#endif /* XF_GW_HAL_PORT_H */
