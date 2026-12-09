/**
 * @file gw_gnss_akf.c
 * @brief V2.0 Implementation of 2-State Cadence-Normalized Continuous-Time IGG-III Robust AKF
 */

#include "gw_gnss_akf.h"
#include <string.h>
#include <math.h>

static double gw_median3_d(double a, double b, double c) {
    if (a > b) {
        double t = a;
        a = b;
        b = t;
    }
    if (b > c) {
        double t = b;
        b = c;
        c = t;
    }
    if (a > b) {
        b = a;
    }
    return b;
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

    ctx->win_size         = hampel_win_size;
    ctx->r_meas_var_mm2   = (meas_std_mm > 0.1) ? (meas_std_mm * meas_std_mm) : 4.0;
    ctx->q_base_accel_var = (base_q_accel > 0.0) ? base_q_accel : 2e-7;
    ctx->current_alpha_q  = 1.0;
    ctx->igg3_k0          = GW_IGG3_DEFAULT_K0;
    ctx->igg3_k1          = GW_IGG3_DEFAULT_K1;

    /* V2.5 IMM-KF reserved defaults (pure CV active in V2.0) */
    ctx->imm_mu_cv          = 1.0;
    ctx->imm_mu_singer      = 0.0;
    ctx->singer_accel_mm_s2 = 0.0;
    ctx->singer_tau_s       = 1800.0;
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
        ctx->kf_initialized  = true;
        ctx->x_pos_mm        = raw_meas_mm;
        ctx->x_vel_mm_s      = 0.0;
        ctx->P00             = ctx->r_meas_var_mm2;
        ctx->P01             = 0.0;
        ctx->P10             = 0.0;
        ctx->P11             = 1e-10;
        ctx->current_alpha_q = 1.0;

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

    /* 1. Cadence-normalized continuous-time quiescent process noise + long-gap velocity damping:
     *    - Active tiers (dt <= 60 s): exact continuous white-acceleration Q(dt)
     *    - Quiescent tiers (dt > 60 s): scale q0 by (60/dt)^3 to prevent dt^3 variance explosion
     *    - Long outage gaps (dt > 7200 s, e.g. multi-hour/multi-day comms drop): exponentially damp
     *      stale pre-outage velocity so pred_pos never coasts unboundedly off into space. */
    double eff_dt_s = dt_s;
    if (dt_s > 7200.0) {
        double damp = exp(-(dt_s - 7200.0) / 7200.0);
        eff_dt_s    = 7200.0 + 7200.0 * (1.0 - damp);
        ctx->x_vel_mm_s *= damp;
    }

    double scale = 1.0;
    if (eff_dt_s > 60.0) {
        double r60 = 60.0 / eff_dt_s;
        scale = r60 * r60 * r60;
    }
    double q0  = ctx->q_base_accel_var * scale;
    double dt2 = eff_dt_s * eff_dt_s;
    double dt3 = dt2 * eff_dt_s;

    double p00_ref = ctx->P00 + eff_dt_s * (ctx->P10 + ctx->P01) + dt2 * ctx->P11 + q0 * (dt3 / 3.0);
    double p01_ref = ctx->P01 + eff_dt_s * ctx->P11 + q0 * (dt2 / 2.0);
    double p10_ref = ctx->P10 + eff_dt_s * ctx->P11 + q0 * (dt2 / 2.0);
    double p11_ref = ctx->P11 + q0 * eff_dt_s;

    /* 2. Tight pre-gated IGG-III three-segment equivalent weight */
    double pred_pos_mm = ctx->x_pos_mm + ctx->x_vel_mm_s * eff_dt_s;
    double r_innov     = raw_meas_mm - pred_pos_mm;
    double meas_std    = sqrt(ctx->r_meas_var_mm2);
    double s_ref_std   = sqrt(p00_ref + ctx->r_meas_var_mm2);
    double std_cap     = (2.2 * meas_std > 2.0) ? (2.2 * meas_std) : 2.0;
    double gate_sigma  = (s_ref_std < std_cap) ? s_ref_std : std_cap;
    double u           = fabs(r_innov) / (gate_sigma + 1e-9);

    double k0 = (ctx->igg3_k0 > 0.5) ? ctx->igg3_k0 : GW_IGG3_DEFAULT_K0;
    double k1 = (ctx->igg3_k1 > k0 + 0.5) ? ctx->igg3_k1 : GW_IGG3_DEFAULT_K1;

    double w          = 1.0;
    bool   is_outlier = false;
    bool   relocked   = false;
    if (u <= k0) {
        w = 1.0;
    } else if (u <= k1) {
        double ratio = (k1 - u) / (k1 - k0);
        w = (k0 / u) * ratio * ratio;
        if (w < 1e-6) {
            w = 1e-6;
        }
    } else {
        w          = 1e-6;
        is_outlier = true;
    }

    /* 2b. V2.0.1 Anti-Lockout Circuit Breaker:
     *     Uncorroborated 1-, 2-, and 3-frame consecutive multipath bursts (30-55 mm) are 100% hard-rejected.
     *     Once >= 4 consecutive epochs (or >= 2 when corroborated by crack sensor) fall on the SAME side
     *     beyond k1 (e.g., GNSS cold-start convergence, real brittle slip step, or post-outage datum shift),
     *     re-anchor cleanly to the median so IGG-III can NEVER permanently lock out real slope motion. */
    uint8_t relock_thresh = corroborated_by_crack ? 2U : 4U;
    if (is_outlier) {
        int8_t osgn = (r_innov >= 0.0) ? 1 : -1;
        if (osgn == ctx->consec_out_sign) {
            if (ctx->consec_out_cnt < 4U) {
                ctx->outlier_buf[ctx->consec_out_cnt] = raw_meas_mm;
                ctx->consec_out_cnt++;
            } else {
                ctx->outlier_buf[0] = ctx->outlier_buf[1];
                ctx->outlier_buf[1] = ctx->outlier_buf[2];
                ctx->outlier_buf[2] = ctx->outlier_buf[3];
                ctx->outlier_buf[3] = raw_meas_mm;
            }
        } else {
            ctx->consec_out_sign = osgn;
            ctx->outlier_buf[0]  = raw_meas_mm;
            ctx->consec_out_cnt  = 1U;
        }

        if (ctx->consec_out_cnt >= relock_thresh) {
            double anchor = (ctx->consec_out_cnt >= 3U)
                                ? gw_median3_d(ctx->outlier_buf[ctx->consec_out_cnt - 3U],
                                               ctx->outlier_buf[ctx->consec_out_cnt - 2U],
                                               ctx->outlier_buf[ctx->consec_out_cnt - 1U])
                                : 0.5 * (ctx->outlier_buf[0] + ctx->outlier_buf[1]);
            ctx->x_pos_mm        = anchor;
            ctx->x_vel_mm_s      = 0.0;
            ctx->P00             = 2.0 * ctx->r_meas_var_mm2;
            ctx->P01             = 0.0;
            ctx->P10             = 0.0;
            ctx->P11             = 1e-8;
            ctx->consec_out_cnt  = 0U;
            ctx->consec_out_sign = 0;
            ctx->consec_med      = 0U;
            ctx->innov_count     = 0U;
            ctx->innov_idx       = 0U;
            ctx->current_alpha_q = 1.0;
            is_outlier           = false;
            relocked             = true;
        } else {
            ctx->total_outliers_rejected++;
        }
    } else {
        ctx->consec_out_cnt  = 0U;
        ctx->consec_out_sign = 0;
    }

    if (relocked) {
        if (out != NULL) {
            out->raw_pos_mm    = raw_meas_mm;
            out->hampel_pos_mm = ctx->x_pos_mm;
            out->akf_pos_mm    = ctx->x_pos_mm;
            out->akf_vel_mm_d  = 0.0;
            out->alpha_q       = 1.0;
            out->is_outlier    = false;
        }
        return;
    }

    /* 3. Gated innovation maneuver detector (outliers contribute 0.0) */
    double gated_r = is_outlier ? 0.0 : (r_innov * w);
    ctx->innov_hist[ctx->innov_idx] = gated_r;
    ctx->innov_idx = (uint8_t)((ctx->innov_idx + 1U) % GW_INNOV_HIST_LEN);
    if (ctx->innov_count < GW_INNOV_HIST_LEN) {
        ctx->innov_count++;
    }

    if (!is_outlier && fabs(r_innov) > 0.65 * meas_std) {
        int8_t sgn = (r_innov > 0.0) ? 1 : -1;
        if (sgn == ctx->consec_sign) {
            if (ctx->consec_med < 255U) {
                ctx->consec_med++;
            }
        } else {
            ctx->consec_sign = sgn;
            ctx->consec_med  = 1U;
        }
    } else if (!is_outlier) {
        ctx->consec_med = 0U;
    }

    double sum_innov = 0.0;
    for (uint8_t i = 0U; i < ctx->innov_count; ++i) {
        sum_innov += ctx->innov_hist[i];
    }
    double norm_bias = fabs(sum_innov) / (sqrt((double)ctx->innov_count) * meas_std + 1e-6);

    double alpha_q = 1.0;
    if (!is_outlier) {
        if (corroborated_by_crack) {
            double nis = fabs(gated_r) / (meas_std + 1e-6);
            alpha_q = 200.0 + 600.0 * nis * nis;
        } else if (ctx->consec_med >= 3U || norm_bias > 1.20) {
            double b2 = norm_bias * norm_bias;
            alpha_q = 280.0 * ((b2 > 1.5) ? b2 : 1.5);
        }
    }
    if (alpha_q > 8000.0) {
        alpha_q = 8000.0;
    }
    ctx->current_alpha_q = alpha_q;

    /* 4. Robust Measurement Update (pure prediction coasting on hard-rejected spikes) */
    double gated_pos_out = pred_pos_mm;
    if (is_outlier) {
        ctx->x_pos_mm = pred_pos_mm;
        ctx->P00      = p00_ref;
        ctx->P01      = p01_ref;
        ctx->P10      = p10_ref;
        ctx->P11      = p11_ref;
    } else {
        double q     = alpha_q * q0;
        double p00_m = ctx->P00 + eff_dt_s * (ctx->P10 + ctx->P01) + dt2 * ctx->P11 + q * (dt3 / 3.0);
        double p01_m = ctx->P01 + eff_dt_s * ctx->P11 + q * (dt2 / 2.0);
        double p10_m = ctx->P10 + eff_dt_s * ctx->P11 + q * (dt2 / 2.0);
        double p11_m = ctx->P11 + q * eff_dt_s;

        double r_eq = ctx->r_meas_var_mm2 / ((w > 1e-6) ? w : 1e-6);
        double S    = p00_m + r_eq;
        double K0   = p00_m / S;
        double K1   = p10_m / S;

        ctx->x_pos_mm   = pred_pos_mm + K0 * r_innov;
        ctx->x_vel_mm_s = ctx->x_vel_mm_s + K1 * r_innov;

        ctx->P00 = (1.0 - K0) * p00_m;
        ctx->P01 = (1.0 - K0) * p01_m;
        ctx->P10 = p10_m - K1 * p00_m;
        ctx->P11 = p11_m - K1 * p01_m;

        gated_pos_out = pred_pos_mm + w * r_innov;
    }

    if (out != NULL) {
        out->raw_pos_mm    = raw_meas_mm;
        out->hampel_pos_mm = gated_pos_out;
        out->akf_pos_mm    = ctx->x_pos_mm;
        out->akf_vel_mm_d  = ctx->x_vel_mm_s * 86400.0;
        out->alpha_q       = alpha_q;
        out->is_outlier    = is_outlier;
    }
}
