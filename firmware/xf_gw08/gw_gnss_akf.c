/**
 * @file gw_gnss_akf.c
 * @brief Implementation of W=11..15 Hampel-MAD Outlier Gate + Bar-Shalom Maneuver-Adaptive Kalman Filter
 */

#include "gw_gnss_akf.h"
#include <string.h>
#include <math.h>

static void sort_small_array(double *arr, uint8_t n) {
    for (uint8_t i = 1U; i < n; ++i) {
        double key = arr[i];
        int8_t j   = (int8_t)i - 1;
        while (j >= 0 && arr[j] > key) {
            arr[j + 1] = arr[j];
            --j;
        }
        arr[j + 1] = key;
    }
}

static double compute_median(const double *src, uint8_t n) {
    double tmp[GW_HAMPEL_MAX_WIN];
    for (uint8_t i = 0U; i < n; ++i) {
        tmp[i] = src[i];
    }
    sort_small_array(tmp, n);
    if ((n & 1U) != 0U) {
        return tmp[n / 2U];
    }
    return 0.5 * (tmp[(n / 2U) - 1U] + tmp[n / 2U]);
}

void gw_gnss_akf_init(gw_gnss_akf_t *ctx,
                      uint8_t hampel_win_size,
                      double meas_std_mm,
                      double base_q_accel) {
    if (ctx == NULL) {
        return;
    }
    memset(ctx, 0, sizeof(gw_gnss_akf_t));

    if (hampel_win_size < GW_HAMPEL_MIN_WIN) {
        hampel_win_size = GW_HAMPEL_MIN_WIN;
    } else if (hampel_win_size > GW_HAMPEL_MAX_WIN) {
        hampel_win_size = GW_HAMPEL_MAX_WIN;
    }
    if ((hampel_win_size & 1U) == 0U) {
        hampel_win_size = (uint8_t)(hampel_win_size + 1U);
        if (hampel_win_size > GW_HAMPEL_MAX_WIN) {
            hampel_win_size = GW_HAMPEL_MAX_WIN;
        }
    }

    ctx->win_size         = hampel_win_size;
    ctx->hampel_nsigma    = 3.5;
    ctx->sigma_floor_mm   = (meas_std_mm > 0.5) ? (0.9 * meas_std_mm) : 1.2;
    ctx->r_meas_var_mm2   = (meas_std_mm > 0.1) ? (meas_std_mm * meas_std_mm) : 4.0;
    ctx->q_base_accel_var = (base_q_accel > 0.0) ? base_q_accel : 2e-7;
    ctx->current_alpha_q  = 1.0;
}

/* Check if the latest 5 raw samples all shifted consistently in the same direction (noisy ramp vs spike) */
static bool is_sustained_kinematic_ramp(const gw_gnss_akf_t *ctx, double med, double meas_std) {
    if (ctx->sample_count < 6U) {
        return false;
    }
    uint8_t pos_cnt = 0U;
    uint8_t neg_cnt = 0U;
    double recent3[3];
    for (uint8_t k = 0U; k < 5U; ++k) {
        int idx = ((int)ctx->write_pos - 1 - (int)k + (int)ctx->win_size * 2) % (int)ctx->win_size;
        double v = ctx->raw_ring[idx];
        if (k < 3U) {
            recent3[k] = v;
        }
        if (v > med + 1.2 * meas_std) {
            pos_cnt++;
        } else if (v < med - 1.2 * meas_std) {
            neg_cnt++;
        }
    }
    if (pos_cnt < 5U && neg_cnt < 5U) {
        return false;
    }
    /* Also verify local continuity among the latest 3 samples (rejects wild 40mm teleportation spikes) */
    double med3 = compute_median(recent3, 3U);
    return (fabs(recent3[0] - med3) <= 5.0 * meas_std);
}

void gw_gnss_akf_update(gw_gnss_akf_t *ctx,
                        double raw_meas_mm,
                        double dt_s,
                        bool corroborated_by_crack,
                        gw_akf_step_out_t *out) {
    if (ctx == NULL) {
        return;
    }
    if (dt_s <= 0.0) {
        dt_s = 1.0;
    }

    if (!ctx->kf_initialized) {
        ctx->raw_ring[0]      = raw_meas_mm;
        ctx->write_pos        = 1U;
        ctx->sample_count     = 1U;
        ctx->prev_raw_mm      = raw_meas_mm;
        ctx->kf_initialized   = true;
        ctx->x_pos_mm         = raw_meas_mm;
        ctx->x_vel_mm_s       = 0.0;
        ctx->P00              = ctx->r_meas_var_mm2;
        ctx->P01              = 0.0;
        ctx->P10              = 0.0;
        ctx->P11              = 1e-6;
        ctx->current_alpha_q  = 1.0;

        if (out != NULL) {
            out->raw_pos_mm    = raw_meas_mm;
            out->hampel_pos_mm = raw_meas_mm;
            out->akf_pos_mm    = raw_meas_mm;
            out->akf_vel_mm_d  = 0.0;
            out->alpha_q       = 1.0;
            out->is_outlier    = false;
        }
        return;
    }

    /* Push raw observation into Hampel ring */
    ctx->raw_ring[ctx->write_pos] = raw_meas_mm;
    ctx->write_pos = (uint8_t)((ctx->write_pos + 1U) % ctx->win_size);
    if (ctx->sample_count < ctx->win_size) {
        ctx->sample_count++;
    }
    ctx->prev_raw_mm = raw_meas_mm;

    double pred_pos_mm = ctx->x_pos_mm + ctx->x_vel_mm_s * dt_s;
    double meas_std    = sqrt(ctx->r_meas_var_mm2);

    /* 1. Stage 1: Hampel-MAD Outlier Gate (W=11..15) with Noisy-Ramp Continuity Release */
    bool   is_outlier = false;
    double gated_z_mm = raw_meas_mm;

    if (ctx->sample_count >= 5U && !corroborated_by_crack) {
        double med = compute_median(ctx->raw_ring, ctx->sample_count);
        double abs_dev[GW_HAMPEL_MAX_WIN];
        for (uint8_t i = 0U; i < ctx->sample_count; ++i) {
            abs_dev[i] = fabs(ctx->raw_ring[i] - med);
        }
        double mad_sigma = 1.4826 * compute_median(abs_dev, ctx->sample_count);
        if (mad_sigma < ctx->sigma_floor_mm) {
            mad_sigma = ctx->sigma_floor_mm;
        }

        if (fabs(raw_meas_mm - med) > (ctx->hampel_nsigma * mad_sigma) &&
            !is_sustained_kinematic_ramp(ctx, med, meas_std)) {
            is_outlier = true;
            gated_z_mm = pred_pos_mm;
            ctx->total_outliers_rejected++;
        }
    }

    /* 2. Stage 2: Bar-Shalom Sliding Innovation Sum Maneuver Detector on GATED innovation */
    double gated_innov = gated_z_mm - pred_pos_mm;
    ctx->innov_hist[ctx->innov_idx] = is_outlier ? 0.0 : gated_innov;
    ctx->innov_idx = (uint8_t)((ctx->innov_idx + 1U) % GW_INNOV_HIST_LEN);
    if (ctx->innov_count < GW_INNOV_HIST_LEN) {
        ctx->innov_count++;
    }

    double sum_innov = 0.0;
    for (uint8_t i = 0U; i < ctx->innov_count; ++i) {
        sum_innov += ctx->innov_hist[i];
    }
    double norm_bias = fabs(sum_innov) / (sqrt((double)ctx->innov_count) * meas_std + 1e-6);

    double alpha_q = 1.0;
    if (corroborated_by_crack) {
        double single_nis = fabs(gated_innov) / (meas_std + 1e-6);
        alpha_q = 200.0 + 600.0 * single_nis * single_nis;
    } else if (norm_bias > 1.20) {
        alpha_q = 250.0 * norm_bias * norm_bias;
    }
    if (alpha_q > 8000.0) {
        alpha_q = 8000.0;
    }
    ctx->current_alpha_q = alpha_q;

    /* Continuous white-noise acceleration Q matrix over dt_s */
    double q   = alpha_q * ctx->q_base_accel_var;
    double dt2 = dt_s * dt_s;
    double dt3 = dt2 * dt_s;
    double Q00 = q * (dt3 / 3.0);
    double Q01 = q * (dt2 / 2.0);
    double Q11 = q * dt_s;

    double p00_m = ctx->P00 + dt_s * (ctx->P10 + ctx->P01) + dt2 * ctx->P11 + Q00;
    double p01_m = ctx->P01 + dt_s * ctx->P11 + Q01;
    double p10_m = ctx->P10 + dt_s * ctx->P11 + Q01;
    double p11_m = ctx->P11 + Q11;

    double S  = p00_m + ctx->r_meas_var_mm2;
    double K0 = p00_m / S;
    double K1 = p10_m / S;

    ctx->x_pos_mm   = pred_pos_mm + K0 * gated_innov;
    ctx->x_vel_mm_s = ctx->x_vel_mm_s + K1 * gated_innov;

    ctx->P00 = (1.0 - K0) * p00_m;
    ctx->P01 = (1.0 - K0) * p01_m;
    ctx->P10 = p10_m - K1 * p00_m;
    ctx->P11 = p11_m - K1 * p01_m;

    if (out != NULL) {
        out->raw_pos_mm    = raw_meas_mm;
        out->hampel_pos_mm = gated_z_mm;
        out->akf_pos_mm    = ctx->x_pos_mm;
        out->akf_vel_mm_d  = ctx->x_vel_mm_s * 86400.0;
        out->alpha_q       = alpha_q;
        out->is_outlier    = is_outlier;
    }
}
