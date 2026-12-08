/**
 * @file gw_blast_correlator.h
 * @brief V2.0 Layer-2 Gateway Relative tx_delay_ms Blast Veto, Two-Sided Median BLAST_STEP,
 *        Post-Blast Single-Sided CUSUM, LPTIM1 Edge Rainfall & Offline 120dB Siren Circuit-Breaker
 *
 * Pure ANSI C99, zero dynamic memory allocation (`malloc`-free), silicon-agnostic.
 * Compile-time ABI lock: sizeof(gw_correlator_ctx_t) <= 4096 bytes.
 */

#ifndef XF_GW_BLAST_CORRELATOR_H
#define XF_GW_BLAST_CORRELATOR_H

#include <stdint.h>
#include <stdbool.h>
#include "../protocol/lora_frame_protocol.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GW_MAX_TRACKED_NODES            32U
#define GW_BLAST_RING_CAP               16U
#define GW_BLAST_SYNC_WINDOW_MS         250U    /* Legacy TCXO UTC ms-of-day sync window (+-250 ms) */
#define GW_BLAST_REL_SYNC_WINDOW_MS     300U    /* V2.0 back-projected T_gw_rx - tx_delay_ms window (+-300 ms) */
#define GW_BLAST_UART_FALLBACK_WIN_MS   2800U   /* V2.0 UART E22 internal LBT arrival fallback window (2.5-3.0 s) */
#define GW_MAX_BLAST_SCHED_WINDOWS      4U      /* Up to 4 daily scheduled blasting windows from SaaS */
#define GW_BLAST_STEP_MAX_0P01MM        500     /* Max permanent loosening step attributed to blast: 5.00 mm */
#define GW_BLAST_STEP_MIN_0P01MM        50      /* Min step worth compensating: 0.50 mm */
#define GW_PRE_SNAP_VEL_TH_0P1MM_D      100     /* >= 10.0 mm/d prior velocity proves genuine collapse wire-snap */

#define GW_POST_BLAST_WATCH_FRAMES      20U     /* Monitor up to 20 post-blast frames via single-sided CUSUM */
#define GW_POST_BLAST_CUSUM_SLACK_MM_M  0.015f  /* Reference slack per minute (~21.6 mm/d) */
#define GW_POST_BLAST_CUSUM_TH_MM       0.18f   /* Single-sided CUSUM reactivation threshold (mm) */
#define GW_RAIN_HOURS_RING              168U    /* 7 days x 24 hours LPTIM1 0.2mm rain-tip ring */

typedef enum {
    GW_DECISION_NORMAL_TELEMETRY     = 0, /* Routine S0 heartbeat -> archive & batch upload */
    GW_DECISION_SINGLE_TRANSIENT     = 1, /* Isolated single-node bump -> log notice, no alarm */
    GW_DECISION_CONFIRMED_MINE_BLAST = 2, /* >=2 nodes shocked in sync (or scheduled blast) -> VETO ALARM! */
    GW_DECISION_MAINTENANCE_WIRE_CUT = 3, /* Wire cut WITHOUT pre-snap creep/velocity -> ops ticket, NO siren! */
    GW_DECISION_ACTIVE_CREEP_WATCH   = 4, /* S2/S3 creep / CUSUM / isolated alert -> wake wired RS485 GNSS */
    GW_DECISION_CRITICAL_EVACUATE    = 5  /* Verified Red/Multi-Source/Dual-Modal/Wire-Snap -> LOCAL SIREN (<10ms)! */
} gw_corr_decision_t;

typedef struct {
    uint16_t start_min_of_day;          /* e.g. 12*60 = 720 (12:00) */
    uint16_t end_min_of_day;            /* e.g. 12*60+30 = 750 (12:30) */
    bool     enabled;
} gw_blast_window_cfg_t;

typedef struct {
    /* 4-byte aligned fields first (compact packing: 80 bytes per node) */
    int32_t  last_raw_crack_0p01mm;
    int32_t  pre_ring_0p01mm[3];        /* Rolling 3 pre-blast crack readings for exact pre-median */
    int32_t  pre_blast_med_0p01mm;
    int32_t  post_ring_0p01mm[3];       /* Post-blast 3-frame settle ring for exact two-sided median */
    int32_t  base_accum_before_blast_0p01mm;
    int32_t  accum_blast_step_0p01mm;   /* Cumulative permanent `BLAST_STEP` offset subtracted from vel */
    int32_t  prev_comp_crack_0p01mm;    /* Previous step-stripped crack position for CUSUM increment */
    float    cusum_pos_mm;              /* Post-blast single-sided CUSUM statistic (mm) */
    int32_t  last_valid_vel_0p1mm_d;    /* Prior deformation velocity for wire-snap provenance check */
    uint32_t last_sample_epoch_s;
    uint32_t last_alert_epoch_s;
    /* 2-byte fields */
    uint16_t node_id;
    int16_t  base_tilt_x_0p01deg;
    int16_t  base_tilt_y_0p01deg;
    /* 1-byte fields */
    uint8_t  pre_cnt;
    uint8_t  pre_wr;
    uint8_t  post_cnt;
    uint8_t  post_blast_watch_left;
    uint8_t  consec_red_orange_frames;
    uint8_t  consec_dual_modal_frames;
    bool     active;
    bool     awaiting_blast_settle;
    bool     step_locked;
    bool     cusum_alerted;
    bool     tilt_init;
    bool     last_is_wired;
} gw_node_state_t;

typedef struct {
    uint64_t gw_rx_ms;                  /* Gateway TCXO arrival timestamp (ms since epoch) */
    uint64_t est_evt_ms;                /* Back-projected event timestamp = gw_rx_ms - tx_delay_ms */
    uint32_t trigger_ms_of_day;         /* Legacy UTC ms-of-day when has_rel_delay == false */
    uint16_t node_id;
    uint16_t pga_mg;
    uint8_t  msg_type;
    uint8_t  warn_level;
    bool     has_rel_delay;
    bool     valid;
} gw_shock_slot_t;

typedef struct {
    gw_shock_slot_t       ring[GW_BLAST_RING_CAP];
    gw_node_state_t       nodes[GW_MAX_TRACKED_NODES];
    gw_blast_window_cfg_t sched_windows[GW_MAX_BLAST_SCHED_WINDOWS];
    uint16_t              rain_hourly_tips[GW_RAIN_HOURS_RING]; /* 0.2 mm/tip over 7 days (336 B) */
    uint32_t              rain_latest_hour;
    uint32_t              confirmed_blast_events;
    uint32_t              compensated_step_events;
    uint8_t               write_idx;
    uint8_t               highest_node_fsm;
    uint8_t               gnss_efuse_mask;
    bool                  siren_latched_on;
    bool                  rain_initialized;
} gw_correlator_ctx_t;

/* Compile-time ABI guard: MUST fit inside 4096-byte CorrBuf in Stage 1/2 Python harnesses */
typedef char gw_static_assert_corr_ctx_le_4096[(sizeof(gw_correlator_ctx_t) <= 4096U) ? 1 : -1];

void gw_correlator_init(gw_correlator_ctx_t *ctx);

/**
 * @brief Configure a daily scheduled mine blasting window (pushed from Cloud C3)
 */
bool gw_correlator_set_blast_window(gw_correlator_ctx_t *ctx,
                                    uint8_t slot_idx,
                                    uint16_t start_min,
                                    uint16_t end_min,
                                    bool enabled);

/**
 * @brief Record hardware LPTIM1 0.2 mm tipping-bucket rain pulses into 7-day hourly ring
 */
void gw_correlator_record_rain_pulses(gw_correlator_ctx_t *ctx,
                                      uint32_t epoch_s,
                                      uint16_t tips_0p2mm);

/**
 * @brief Compute 7-day antecedent effective rainfall R_e (K=0.82) and latest 1h intensity I_1h (mm)
 */
float gw_correlator_get_effective_rain_mm(const gw_correlator_ctx_t *ctx,
                                          uint32_t epoch_s,
                                          float *out_rain_1h_mm);

/**
 * @brief V2.0 Gateway frame ingestion with millisecond TCXO arrival timestamp (`gw_rx_epoch_s`, `gw_rx_sub_ms`)
 */
gw_corr_decision_t gw_correlator_ingest_frame_rx(gw_correlator_ctx_t *ctx,
                                                 uint32_t gw_rx_epoch_s,
                                                 uint32_t gw_rx_sub_ms,
                                                 xf_lora_uplink_frame_t *frame_inout,
                                                 bool *out_pulse_siren);

/**
 * @brief Backward-compatible V1.1 ingestion wrapper (delegates to `gw_correlator_ingest_frame_rx`)
 */
gw_corr_decision_t gw_correlator_ingest_frame(gw_correlator_ctx_t *ctx,
                                              uint32_t epoch_s,
                                              xf_lora_uplink_frame_t *frame_inout,
                                              bool *out_pulse_siren);

uint8_t gw_schedule_gnss_efuse(gw_correlator_ctx_t *ctx,
                               uint32_t utc_epoch_s,
                               float rain_1h_mm,
                               uint8_t configured_gnss_ports_mask);

/** Lookup cumulative `BLAST_STEP` offset (in 0.01 mm) recorded for a given node */
int32_t gw_correlator_get_node_blast_step_0p01mm(const gw_correlator_ctx_t *ctx, uint16_t node_id);

#ifdef __cplusplus
}
#endif

#endif /* XF_GW_BLAST_CORRELATOR_H */
