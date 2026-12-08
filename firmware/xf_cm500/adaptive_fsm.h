/**
 * @file adaptive_fsm.h
 * @brief V2.0 4-Tier Adaptive Variable-Frequency FSM, 5-Point Encoder Median & Env Sag Diagnostic
 */

#ifndef XF_ADAPTIVE_FSM_H
#define XF_ADAPTIVE_FSM_H

#include <stdint.h>
#include <stdbool.h>
#include "../protocol/lora_frame_protocol.h"
#include "blast_filter_mcu.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FSM_S0_SLEEP    = 0, /* 1 sample / 30-60 min (normal quiescent state, <35 uA) */
    FSM_S1_JUDGE    = 1, /* 4s dynamic transient discrimination window */
    FSM_S2_CREEP    = 2, /* 1 sample / 5-10 min (5 <= v < 20 mm/d) */
    FSM_S3_ACCEL    = 3, /* 1 sample / 1 min  (20 <= v < 100 mm/d or rain-tightened alert) */
    FSM_S4_CRITICAL = 4  /* 1 sample / 5-10 s (v >= 100 mm/d, T >= 80 deg, or critical wire-break) */
} xf_fsm_state_t;

/* ==================== 5-Point Magnetic Encoder Median Pre-Filter (24 Bytes RAM) ==================== */
typedef struct {
    float   buf[5];
    uint8_t count;
    uint8_t wr_idx;
} xf_median5_ctx_t;

void  xf_median5_init(xf_median5_ctx_t *ctx);
float xf_median5_filter_f32(xf_median5_ctx_t *ctx, float raw_sample_mm);

/* ==================== Low-Temp Icing / Gale Catenary Sag Diagnostic (Diagnostic-Only) ==================== */
/**
 * @brief Evaluate whether wire pull-out matches freezing icing / gale catenary sag (`XF_EXT_FLAG_ENV_SAG_SUSPECT`).
 * @note  MUST use STM32L431 factory TS_CAL1/TS_CAL2 calibrated internal ADC temperature (NOT uncalibrated LIS2DW12!).
 *        SAFETY RULE: This flag is strictly diagnostic and MUST NEVER suppress or downgrade Orange/Red alarms.
 */
bool xf_diagnose_env_sag_suspect(float mcu_cal_temp_c,
                                 float crack_delta_mm,
                                 bool crack_non_monotonic_jitter,
                                 float vib_rms_g,
                                 float dom_freq_hz,
                                 float tilt_delta_deg);

typedef struct {
    xf_fsm_state_t       state;
    xf_dzt_warn_level_t  warn_level;
    uint32_t             current_period_s;
    uint32_t             quiet_accum_s;       /* Duration of low-velocity stability for safe de-escalation */
    float                ref_creep_vel_mm_d;  /* Baseline steady-state creep rate v_const (mm/d) */
    float                rain_factor;         /* [0.80 .. 1.00]: <1.0 tightens thresholds during heavy rain */
    float                last_tangent_deg;    /* Latest SKLGP Improved Tangent Angle T (0..90 deg) */
    uint8_t              blast_reject_count;  /* Rolling count of locally suppressed mine blasts */
    bool                 use_burst_ch_b;      /* True = transmit on 498.5 MHz SF7 high-priority channel */
    uint8_t              truck_reject_count;  /* V2.0: Rolling count of locally suppressed haul-truck pass-bys */
} xf_adaptive_fsm_t;

void xf_fsm_init(xf_adaptive_fsm_t *fsm, float ref_creep_vel_mm_d);

/**
 * @brief Compute SKLGP Improved Tangent Angle T = atan((v / v_ref)) in degrees
 */
float xf_compute_improved_tangent_deg(float current_vel_mm_d, float ref_creep_vel_mm_d);

/**
 * @brief Update FSM state & warning level after either a routine sample or a 4s wakeup window
 * @param fsm             Pointer to state machine instance
 * @param vel_mm_d        Latest smoothed deformation rate (mm/d)
 * @param dt_elapsed_s    Elapsed seconds since previous evaluation
 * @param micro_swarm     True if karst rock micro-seismic event rate exceeded mu + 3*sigma
 * @param win_res         Optional pointer to 4s wakeup classifier output (NULL for scheduled routine tick)
 * @return Next LoRa message type to transmit (or 0 if silent)
 */
xf_msg_type_t xf_fsm_step(xf_adaptive_fsm_t *fsm,
                          float vel_mm_d,
                          uint32_t dt_elapsed_s,
                          bool micro_swarm,
                          const xf_judge_window_result_t *win_res);

#ifdef __cplusplus
}
#endif

#endif /* XF_ADAPTIVE_FSM_H */
