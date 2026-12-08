/**
 * @file lora_frame_protocol.h
 * @brief Frozen V1.1 36-Byte Little-Endian Node<->Gateway<->Cloud Protocol & Cloud App-Layer ACK Spec
 *
 * Hard Constraints Enforced:
 *   1. Strict 36-byte packed little-endian binary layout (`#pragma pack(push, 1)` + explicit LE byte codec)
 *   2. Protocol Version `0x11` (V1.1) + `CRC-16/MODBUS` over bytes [0..33] stored at [34..35]
 *   3. Reserved future `XF-CM500` fields locked in place:
 *      - `decay_ratio_pct` (uint8_t, 0..100% tail energy decay ratio, 0xFF = N/A)
 *      - `ms_event_cnt`    (uint16_t, natural micro-seismic fracture count in window)
 *      - `ext_flags`       (uint8_t, pre-snap creep indicator, blast candidate, wired sensor flag)
 *   4. Mandatory Cloud Application-Layer ACK parser (`xf_parse_cloud_ack_json`) to prevent transparent
 *      4G DTU (`E840-TTL`) silent packet drops from prematurely deleting offline spooler records.
 */

#ifndef XF_LORA_FRAME_PROTOCOL_H
#define XF_LORA_FRAME_PROTOCOL_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ==================== Regulatory Hardware Lock Constants ==================== */
#define XF_LORA_FREQ_MIN_HZ         470000000UL
#define XF_LORA_FREQ_MAX_HZ         510000000UL
#define XF_LORA_CH_A_POLL_HZ        475500000UL  /* Channel A: Routine heartbeat & polling (SF9) */
#define XF_LORA_CH_B_BURST_HZ       498500000UL  /* Channel B: Critical burst & wire-break (SF7) */
#define XF_LORA_MAX_TX_POWER_DBM    17           /* Hard cap: 17 dBm == 50 mW e.r.p. */
#define XF_LORA_MAX_AIRTIME_MS      850U         /* Safety margin under 1000 ms statutory limit */
#define XF_LORA_LBT_RSSI_TH_DBM     (-85)        /* DZ/T 0450 Sec 7.2.2.2.3 LBT sense threshold */
#define XF_LORA_SF_MIN              7U           /* Minimum LoRa spreading factor */
#define XF_LORA_SF_MAX_BW125        10U          /* Hard cap at BW=125kHz: SF10=494ms; SF11(988ms)/SF12(1975ms) banned */
#define XF_LORA_DEFAULT_BW_HZ       125000UL     /* Default 125 kHz channel bandwidth */
#define XF_LORA_DEFAULT_CR_IDX      1U           /* Coding Rate 4/5 (cr_idx=1..4 => 4/5..4/8) */
#define XF_LORA_DEFAULT_PREAMBLE    8U           /* Standard 8-symbol preamble */

#define XF_FRAME_MAGIC              0x4658U      /* Little-endian 'X' (0x58), 'F' (0x46) */
#define XF_PROTO_VERSION            0x11U        /* V1.1 Frozen 36-Byte Contract */
#define XF_UPLINK_FRAME_SIZE        36U          /* Fixed 36-byte little-endian air frame */

#define XF_DECAY_RATIO_NA           0xFFU        /* Sentinel when no dynamic shock window occurred */
#define XF_DOM_FREQ_INVALID_BYTE    0x00U        /* Sentinel: quiet-gating rejected ambient f0 refresh */
#define XF_REL_TX_DELAY_MAX_MS      30000UL      /* Max valid local tx_delay_ms when XF_EXT_FLAG_REL_TX_DELAY=1 */

/* ==================== Uplink Message Types ==================== */
typedef enum {
    XF_MSG_HEARTBEAT        = 0x01, /* S0 routine scheduled inspection */
    XF_MSG_BLAST_DIGEST     = 0x02, /* Transient shock summary (sent to GW for multi-node sync check!) */
    XF_MSG_CREEP_DATA       = 0x03, /* S2/S3 active deformation & tangent angle telemetry */
    XF_MSG_CRITICAL_BURST   = 0x04, /* S4 rapid impending-failure stream */
    XF_MSG_WIRE_BREAK_ALERT = 0x05, /* Wire snap event with pre-snap creep provenance */
    XF_MSG_TAMPER_ALERT     = 0x06, /* Enclosure anti-tamper switch triggered (DZ/T 0450 Sec 6.5) */
    XF_MSG_WIRED_SENSOR     = 0x07  /* Normalized wired RS485 GNSS / crack / tilt sample on GW08 */
} xf_msg_type_t;

/* ==================== DZ/T 0450-2023 Warning Level Codes ==================== */
/* DZ/T 0450 Sec 8.6.15: 0=Red(I), 1=Orange(II), 2=Yellow(III), 3=Blue(IV), 4=Normal */
typedef enum {
    XF_WARN_RED_CRITICAL    = 0,
    XF_WARN_ORANGE_ALERT    = 1,
    XF_WARN_YELLOW_CAUTION  = 2,
    XF_WARN_BLUE_ATTENTION  = 3,
    XF_WARN_NORMAL          = 4
} xf_dzt_warn_level_t;

/* ==================== `ext_flags` Bit Definitions (Byte [33]) ==================== */
#define XF_EXT_FLAG_PRE_SNAP_CREEP      (1U << 0) /* 1 = Monotonic positive opening rate existed before wire snap */
#define XF_EXT_FLAG_LOCAL_BLAST_HINT    (1U << 1) /* 1 = Node local 4s dynamic features matched blast hint */
#define XF_EXT_FLAG_WIRED_RS485_SRC     (1U << 2) /* 1 = Originated from GW08 local isolated RS485 port */
#define XF_EXT_FLAG_BLAST_STEP_COMP     (1U << 3) /* 1 = Gateway subtracted permanent blast step offset from vel */
#define XF_EXT_FLAG_FREQ_0P1HZ          (1U << 4) /* 1 = Byte [26] encoded at 0.1 Hz step (0..25.5 Hz); 0 = 0.5 Hz */
#define XF_EXT_FLAG_REL_TX_DELAY        (1U << 5) /* 1 = Bytes [8..11] carry relative tx_delay_ms (NOT UTC ms-of-day) */
#define XF_EXT_FLAG_ENV_SAG_SUSPECT     (1U << 6) /* 1 = Diagnostic-only icing/wind catenary sag tag (NEVER mutes alarm) */

/* ==================== 36-Byte Packed Little-Endian Uplink Binary Frame ==================== */
#pragma pack(push, 1)
typedef struct {
    uint16_t magic;                 /* [0..1]   0x4658 ('X','F' LE) */
    uint8_t  proto_ver;             /* [2]      0x11 (V1.1) */
    uint8_t  msg_type;              /* [3]      xf_msg_type_t */
    uint16_t node_id;               /* [4..5]   Node / channel address (1..65534, LE) */
    uint16_t seq_num;               /* [6..7]   Rolling frame sequence number (LE) */
    uint32_t trigger_ms_of_day;     /* [8..11]  UTC ms-of-day (bit5=0) OR local relative tx_delay_ms (bit5=1) */
    int32_t  crack_0p01mm;          /* [12..15] Cumulative displacement in 0.01 mm (LE) */
    int32_t  vel_0p1mm_d;           /* [16..19] Deformation rate in 0.1 mm/day (LE) */
    int16_t  tilt_x_0p01deg;        /* [20..21] Pitch tilt in 0.01 deg (LE) */
    int16_t  tilt_y_0p01deg;        /* [22..23] Roll tilt in 0.01 deg (LE) */
    uint16_t pga_mg;                /* [24..25] Peak 3-axis dynamic acceleration in mg (LE) */
    uint8_t  dom_freq_0p5hz;        /* [26]     Dom freq: 0.5 Hz step (bit4=0) or 0.1 Hz step (bit4=1); 0=invalid */
    uint8_t  state_flags;           /* [27]     [2:0]=FSM(0..4), [3]=wire_snap, [4]=tamper, [7:5]=warn_lvl */
    uint8_t  vbat_0p1v;             /* [28]     Battery voltage in 0.1 V (e.g. 132 = 13.2V) */
    uint8_t  blast_reject_cnt;      /* [29]     Node cumulative suppressed blast count (mod 256) */
    uint8_t  decay_ratio_pct;       /* [30]     Fixed-point uint8_t: 0..100 (%) tail energy decay, 0xFF=N/A */
    uint16_t ms_event_cnt;          /* [31..32] Natural micro-seismic fracture impulse count (LE) */
    uint8_t  ext_flags;             /* [33]     Extended provenance & blast-step bitmask */
    uint16_t crc16;                 /* [34..35] CRC-16/MODBUS over bytes [0..33] (LE) */
} xf_lora_uplink_frame_t;
#pragma pack(pop)

/* Compile-time size assertion: MUST be strictly 36 bytes */
typedef char xf_static_assert_frame_36b[(sizeof(xf_lora_uplink_frame_t) == 36U) ? 1 : -1];

/* ==================== DZ/T 0450-2023 Downlink Parameter Struct ==================== */
typedef struct {
    char     sensor_id[24];
    uint32_t sample_intv_s;
    uint32_t upload_intv_s;
    uint32_t plus_intv_s;
    float    rain_tighten_factor;
} xf_sensor_time_cfg_t;

/* ==================== Cloud Application-Layer ACK Struct ==================== */
typedef struct {
    uint32_t acked_msg_id;          /* Matches `msg_id` in gateway uplink JSON */
    bool     status_ok;             /* true only if cloud explicitly confirmed `"status":"ok"` */
    uint32_t server_epoch_s;        /* Optional cloud timestamp for RTC drift sanity check */
} xf_cloud_ack_t;

/* ==================== API Prototypes ==================== */
uint16_t xf_crc16_modbus(const uint8_t *data, size_t len);

bool xf_validate_rf_compliance(uint32_t freq_hz, int8_t tx_power_dbm, uint16_t airtime_ms);

/**
 * @brief Exact integer-arithmetic Semtech SX126x LoRa Time-on-Air ceiling (ms)
 *        (Explicit header, CRC enabled, automatic LDRO when T_sym >= 16 ms).
 */
uint32_t xf_calc_lora_airtime_ms(uint8_t sf,
                                 uint32_t bw_hz,
                                 uint8_t cr_idx,
                                 uint16_t preamble_syms,
                                 uint8_t payload_len);

/**
 * @brief Enforce MIIT No. 52 (2019) 470-510 MHz compliance + hard SF7-SF10 cap at BW=125 kHz
 */
bool xf_validate_lora_rf_params(uint32_t freq_hz,
                                int8_t tx_power_dbm,
                                uint8_t sf,
                                uint32_t bw_hz,
                                uint8_t payload_len);

/**
 * @brief Encode dominant frequency into 1-byte wire field (`0x00` reserved for quiet-gate invalid)
 */
uint8_t xf_encode_dom_freq_byte(float freq_hz, bool use_0p1hz_scale);

/**
 * @brief Decode dominant frequency (Hz) respecting `XF_EXT_FLAG_FREQ_0P1HZ` (returns 0.0f if invalid)
 */
float xf_decode_dom_freq_hz(const xf_lora_uplink_frame_t *frame);

/**
 * @brief Extract relative `tx_delay_ms` ONLY when `XF_EXT_FLAG_REL_TX_DELAY` is set and <= 30000 ms
 */
bool xf_extract_rel_tx_delay_ms(const xf_lora_uplink_frame_t *frame, uint32_t *out_delay_ms);

/**
 * @brief Explicit endian-safe serializer into 36-byte little-endian wire buffer + CRC16
 */
void xf_encode_uplink_le36(const xf_lora_uplink_frame_t *src, uint8_t out_wire[XF_UPLINK_FRAME_SIZE]);

/**
 * @brief Explicit endian-safe deserializer + magic/version/CRC16 verifier from 36-byte wire buffer
 */
bool xf_decode_uplink_le36(const uint8_t wire[XF_UPLINK_FRAME_SIZE], xf_lora_uplink_frame_t *out_frame);

void xf_pack_uplink_frame(xf_lora_uplink_frame_t *frame);

bool xf_verify_uplink_frame(const xf_lora_uplink_frame_t *frame);

bool xf_handle_dz0450_setsensortime(const char *cmd_str,
                                    xf_sensor_time_cfg_t *cfg_inout,
                                    char *resp_buf,
                                    size_t resp_buf_size);

/**
 * @brief Parse Cloud -> Gateway application-layer ACK JSON:
 *        e.g. `{"cmd":"cloud_ack","msg_id":10042,"status":"ok","server_epoch":1796300000}`
 */
bool xf_parse_cloud_ack_json(const char *json_str, xf_cloud_ack_t *out_ack);

#ifdef __cplusplus
}
#endif

#endif /* XF_LORA_FRAME_PROTOCOL_H */
