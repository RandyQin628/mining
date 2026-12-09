/**
 * @file gw_gnss_akf.h
 * @brief V2.0 Layer-2 Gateway 2-State Continuous-Time IGG-III Robust Adaptive Kalman Filter (CT-IGG3-AKF)
 *
 * Hard Constraints:
 *   - Strictly 2-state Constant-Velocity [s (mm), v (mm/s)] in V2.0 (avoids dt^5/20 white-jerk explosion at dt=1800s)
 *   - Cadence-normalized quiescent Q(dt) across 1800s <-> 10s (180x variable sampling)
 *   - IGG-III three-segment equivalent weight (k0=2.0, k1=4.5) with tight S_ref pre-gate
 *   - Reserved V2.5 Bounded Singer-OU Dual-Model IMM-KF fields inside struct
 *   - Compile-time size lock: sizeof(gw_gnss_akf_t) <= 512 bytes (100% ABI compatible with AkfCtxC)
 */

#ifndef XF_GW_GNSS_AKF_H
#define XF_GW_GNSS_AKF_H

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GW_HAMPEL_MIN_WIN       11U
#define GW_HAMPEL_DEFAULT_WIN   13U
#define GW_HAMPEL_MAX_WIN       15U
#define GW_INNOV_HIST_LEN       4U

#define GW_IGG3_DEFAULT_K0      2.0
#define GW_IGG3_DEFAULT_K1      4.5

typedef struct {
    /* 2-State Continuous-Time Constant-Velocity KF [s (mm), v (mm/s)] */
    double   x_pos_mm;
    double   x_vel_mm_s;
    double   P00, P01, P10, P11;
    double   q_base_accel_var;
    double   r_meas_var_mm2;
    double   current_alpha_q;

    /* IGG-III robust equivalent-weight parameters */
    double   igg3_k0;
    double   igg3_k1;

    /* Gated innovation maneuver detector (4-step sliding sum + consecutive same-sign counter) */
    double   innov_hist[GW_INNOV_HIST_LEN];

    /* V2.0.1 Anti-lockout re-anchor buffer (rejects 1-3 frame multipath bursts; re-locks at >=4 frames, or >=2 if crack-corroborated) */
    double   outlier_buf[4];

    /* Reserved V2.5 Bounded Singer-OU Dual-Model IMM-KF interface fields */
    double   imm_mu_cv;
    double   imm_mu_singer;
    double   singer_accel_mm_s2;
    double   singer_tau_s;

    /* Counters & flags */
    uint32_t total_outliers_rejected;
    uint8_t  win_size;                      /* Retained for API parity with legacy callers */
    uint8_t  innov_idx;
    uint8_t  innov_count;
    int8_t   consec_sign;                   /* +1 / -1 sign of consecutive medium innovations */
    uint8_t  consec_med;                    /* Count of consecutive same-sign medium innovations */
    int8_t   consec_out_sign;               /* +1 / -1 sign of consecutive hard-rejected innovations */
    uint8_t  consec_out_cnt;                /* Consecutive same-sign hard rejections (re-locks at >=3) */
    bool     kf_initialized;
} gw_gnss_akf_t;

/* Compile-time ABI guard: MUST fit inside 512-byte AkfCtxC buffers in Stage 1/2 harnesses */
typedef char gw_static_assert_akf_ctx_le_512[(sizeof(gw_gnss_akf_t) <= 512U) ? 1 : -1];

typedef struct {
    double raw_pos_mm;
    double hampel_pos_mm;                   /* V2.0: IGG-III equivalent gated position (pred + w*r) */
    double akf_pos_mm;
    double akf_vel_mm_d;
    double alpha_q;
    bool   is_outlier;
} gw_akf_step_out_t;

void gw_gnss_akf_init(gw_gnss_akf_t *ctx,
                      uint8_t hampel_win_size,
                      double meas_std_mm,
                      double base_q_accel);

void gw_gnss_akf_update(gw_gnss_akf_t *ctx,
                        double raw_meas_mm,
                        double dt_s,
                        bool corroborated_by_crack,
                        gw_akf_step_out_t *out);

#ifdef __cplusplus
}
#endif

#endif /* XF_GW_GNSS_AKF_H */
