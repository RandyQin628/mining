/**
 * @file gw_thermal_rls.c
 * @brief Implementation of First-Difference Innovation-Gated 24h+12h Harmonic RLS (`Diff-RLS`)
 */

#include "gw_thermal_rls.h"
#include <math.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static void eval_harmonic_basis(uint32_t epoch_s, float h_out[4]) {
    double frac_day = (double)(epoch_s % 86400UL) / 86400.0;
    double w1       = 2.0 * M_PI * frac_day;
    double w2       = 2.0 * w1;
    h_out[0] = (float)cos(w1);
    h_out[1] = (float)sin(w1);
    h_out[2] = (float)cos(w2);
    h_out[3] = (float)sin(w2);
}

void gw_thermal_rls_init(gw_thermal_rls_t *ctx) {
    if (ctx == NULL) {
        return;
    }
    memset(ctx, 0, sizeof(gw_thermal_rls_t));
    for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
        ctx->P[i][i] = 100.0f;
    }
    ctx->lambda_ff      = 0.992f;
    ctx->innov_gate_mm  = 0.35f;
    ctx->max_drift_mm_d = 15.0f;
}

void gw_thermal_rls_step(gw_thermal_rls_t *ctx,
                         uint32_t epoch_s,
                         double raw_mm,
                         bool freeze_hint,
                         double *out_comp_mm) {
    if (ctx == NULL) {
        if (out_comp_mm != NULL) {
            *out_comp_mm = raw_mm;
        }
        return;
    }

    float h1[4];
    eval_harmonic_basis(epoch_s, h1);

    if (!ctx->initialized) {
        ctx->initialized   = true;
        ctx->first_epoch_s = epoch_s;
        ctx->prev_epoch_s  = epoch_s;
        ctx->prev_raw_mm   = raw_mm;
        ctx->last_frozen   = false;
        if (out_comp_mm != NULL) {
            *out_comp_mm = raw_mm;
        }
        return;
    }

    /* Duplicate or out-of-order epoch: apply frozen AC compensation without corrupting P/theta */
    if (epoch_s <= ctx->prev_epoch_s) {
        double ac_mm = (double)h1[0] * (double)ctx->theta[1] +
                       (double)h1[1] * (double)ctx->theta[2] +
                       (double)h1[2] * (double)ctx->theta[3] +
                       (double)h1[3] * (double)ctx->theta[4];
        if (out_comp_mm != NULL) {
            *out_comp_mm = raw_mm - ac_mm;
        }
        return;
    }

    float h0[4];
    eval_harmonic_basis(ctx->prev_epoch_s, h0);

    double dt_days = (double)(epoch_s - ctx->prev_epoch_s) / 86400.0;
    float  phi[GW_RLS_DIM];
    phi[0] = (float)dt_days;
    phi[1] = h1[0] - h0[0];
    phi[2] = h1[1] - h0[1];
    phi[3] = h1[2] - h0[2];
    phi[4] = h1[3] - h0[3];

    float ds   = (float)(raw_mm - ctx->prev_raw_mm);
    float pred = 0.0f;
    for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
        pred += phi[i] * ctx->theta[i];
    }
    float err = ds - pred;

    bool converged = ((epoch_s - ctx->first_epoch_s) >= 172800UL) && (ctx->update_count >= 48UL);
    float inst_rate_mm_d = (dt_days > 1e-4) ? (fabsf(ds) / (float)dt_days) : 0.0f;
    /* V2.0.1: Always reject unphysical single-step jumps (|ds| > 3.0 mm, e.g. cold-start or
     * AKF re-lock steps) even during the first 48h warm-up so theta[1..4] can NEVER be poisoned. */
    bool freeze    = freeze_hint ||
                     (dt_days > 0.25) ||
                     (fabsf(ds) > 3.0f) ||
                     (converged && (fabsf(err) > ctx->innov_gate_mm ||
                                    inst_rate_mm_d > ctx->max_drift_mm_d));

    if (!freeze) {
        float Pphi[GW_RLS_DIM];
        for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
            float acc = 0.0f;
            for (uint8_t j = 0U; j < GW_RLS_DIM; ++j) {
                acc += ctx->P[i][j] * phi[j];
            }
            Pphi[i] = acc;
        }

        float denom = ctx->lambda_ff;
        for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
            denom += phi[i] * Pphi[i];
        }

        if (denom > 1e-6f) {
            float K[GW_RLS_DIM];
            float phiP[GW_RLS_DIM];
            for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
                K[i] = Pphi[i] / denom;
                float acc = 0.0f;
                for (uint8_t j = 0U; j < GW_RLS_DIM; ++j) {
                    acc += phi[j] * ctx->P[j][i];
                }
                phiP[i] = acc;
            }

            for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
                ctx->theta[i] += K[i] * err;
            }
            /* Physical amplitude guards: diurnal/semidiurnal thermal harmonics <= +-4.0 mm */
            if (ctx->theta[0] > 25.0f) {
                ctx->theta[0] = 25.0f;
            } else if (ctx->theta[0] < -25.0f) {
                ctx->theta[0] = -25.0f;
            }
            for (uint8_t i = 1U; i < GW_RLS_DIM; ++i) {
                if (ctx->theta[i] > 4.0f) {
                    ctx->theta[i] = 4.0f;
                } else if (ctx->theta[i] < -4.0f) {
                    ctx->theta[i] = -4.0f;
                }
            }

            float inv_lam = 1.0f / ctx->lambda_ff;
            for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
                for (uint8_t j = 0U; j < GW_RLS_DIM; ++j) {
                    ctx->P[i][j] = (ctx->P[i][j] - K[i] * phiP[j]) * inv_lam;
                }
            }

            /* Enforce symmetry & numerical positive-definite bounds for long-running float32 MCU stability */
            for (uint8_t i = 0U; i < GW_RLS_DIM; ++i) {
                for (uint8_t j = (uint8_t)(i + 1U); j < GW_RLS_DIM; ++j) {
                    float sym = 0.5f * (ctx->P[i][j] + ctx->P[j][i]);
                    ctx->P[i][j] = sym;
                    ctx->P[j][i] = sym;
                }
                if (ctx->P[i][i] < 1e-6f) {
                    ctx->P[i][i] = 1e-6f;
                } else if (ctx->P[i][i] > 500.0f) {
                    ctx->P[i][i] = 500.0f;
                }
            }
            ctx->update_count++;
        }
    }

    ctx->prev_epoch_s = epoch_s;
    ctx->prev_raw_mm  = raw_mm;
    ctx->last_frozen  = freeze;

    /* Subtract ONLY zero-mean 24h + 12h periodic AC terms (never subtract DC baseline or linear creep!) */
    double ac_mm = (double)h1[0] * (double)ctx->theta[1] +
                   (double)h1[1] * (double)ctx->theta[2] +
                   (double)h1[2] * (double)ctx->theta[3] +
                   (double)h1[3] * (double)ctx->theta[4];
    if (out_comp_mm != NULL) {
        *out_comp_mm = raw_mm - ac_mm;
    }
}
