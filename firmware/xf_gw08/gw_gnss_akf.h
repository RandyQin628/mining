/**
 * @file gw_gnss_akf.h
 * @brief Layer-2 Gateway Hampel-MAD Outlier Gate (W=11..15) + Maneuver-Adaptive Kalman Filter (AKF)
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

typedef struct {
    /* Stage 1: Hampel-MAD configuration & raw ring buffer */
    uint8_t  win_size;                      /* Odd integer in [11 .. 15] */
    uint8_t  sample_count;
    uint8_t  write_pos;
    double   raw_ring[GW_HAMPEL_MAX_WIN];
    double   prev_raw_mm;
    uint8_t  monotonic_raw_steps;           /* Counts strictly monotonic raw steps to distinguish ramp vs glitch */
    double   hampel_nsigma;                 /* Default 3.5 */
    double   sigma_floor_mm;                /* Minimum scale floor (mm) */

    /* Stage 2: 2-State Constant-Velocity Adaptive Kalman Filter [s (mm), v (mm/s)] */
    bool     kf_initialized;
    double   x_pos_mm;
    double   x_vel_mm_s;
    double   P00, P01, P10, P11;
    double   q_base_accel_var;
    double   r_meas_var_mm2;
    double   current_alpha_q;

    /* Bar-Shalom sliding 4-step gated innovation window for rapid maneuver detection */
    double   innov_hist[GW_INNOV_HIST_LEN];
    uint8_t  innov_idx;
    uint8_t  innov_count;
    uint32_t total_outliers_rejected;
} gw_gnss_akf_t;

typedef struct {
    double raw_pos_mm;
    double hampel_pos_mm;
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
