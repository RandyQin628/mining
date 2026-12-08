/**
 * @file gw_thermal_rls.h
 * @brief V2.0 Layer-2 Gateway First-Difference Innovation-Gated 24h+12h Harmonic RLS (`Diff-RLS`)
 *
 * Strips diurnal/semidiurnal pull-wire thermal expansion WITHOUT:
 *   1. Locking up its innovation gate on steady 3-10 mm/d linear slope creep
 *   2. Subtracting or swallowing cumulative linear or accelerating landslide displacement
 *
 * Pure ANSI C99, zero dynamic memory allocation, <= 256 Bytes per channel.
 */

#ifndef XF_GW_THERMAL_RLS_H
#define XF_GW_THERMAL_RLS_H

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GW_RLS_DIM 5U /* [v_drift_mm_d, a1_cos24, b1_sin24, a2_cos12, b2_sin12] */

typedef struct {
    double   prev_raw_mm;
    float    theta[GW_RLS_DIM];
    float    P[GW_RLS_DIM][GW_RLS_DIM];
    uint32_t first_epoch_s;
    uint32_t prev_epoch_s;
    uint32_t update_count;
    float    lambda_ff;
    float    innov_gate_mm;
    float    max_drift_mm_d;
    bool     initialized;
    bool     last_frozen;
} gw_thermal_rls_t;

/* Compile-time RAM lock: ~160 Bytes per channel (<= 256 B) */
typedef char gw_static_assert_rls_ctx_le_256[(sizeof(gw_thermal_rls_t) <= 256U) ? 1 : -1];

void gw_thermal_rls_init(gw_thermal_rls_t *ctx);

/**
 * @brief Ingest one raw pull-wire sample and output AC-harmonic-compensated displacement (mm).
 *        Subtracts ONLY the 4 zero-mean periodic components (preserves 100% of DC offset & creep).
 */
void gw_thermal_rls_step(gw_thermal_rls_t *ctx,
                         uint32_t epoch_s,
                         double raw_mm,
                         bool freeze_hint,
                         double *out_comp_mm);

#ifdef __cplusplus
}
#endif

#endif /* XF_GW_THERMAL_RLS_H */
