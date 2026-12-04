/**
 * @file adaptive_fsm.c
 * @brief Implementation of SKLGP Improved Tangent Angle & 4-Tier Variable-Frequency FSM
 */

#include "adaptive_fsm.h"
#include <math.h>
#include <stddef.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

void xf_fsm_init(xf_adaptive_fsm_t *fsm, float ref_creep_vel_mm_d) {
    if (fsm == NULL) {
        return;
    }
    fsm->state              = FSM_S0_SLEEP;
    fsm->warn_level         = XF_WARN_NORMAL;
    fsm->current_period_s   = 3600U;
    fsm->quiet_accum_s      = 0U;
    fsm->ref_creep_vel_mm_d = (ref_creep_vel_mm_d > 0.5f) ? ref_creep_vel_mm_d : 5.0f;
    fsm->rain_factor        = 1.0f;
    fsm->last_tangent_deg   = 0.0f;
    fsm->blast_reject_count = 0U;
    fsm->use_burst_ch_b     = false;
}

float xf_compute_improved_tangent_deg(float current_vel_mm_d, float ref_creep_vel_mm_d) {
    if (current_vel_mm_d <= 0.0f) {
        return 0.0f;
    }
    float v_ref = (ref_creep_vel_mm_d > 0.5f) ? ref_creep_vel_mm_d : 5.0f;
    double rad  = atan((double)(current_vel_mm_d / v_ref));
    return (float)(rad * 180.0 / M_PI);
}

static void apply_tier_schedule(xf_adaptive_fsm_t *fsm, xf_fsm_state_t target) {
    fsm->state = target;
    switch (target) {
        case FSM_S4_CRITICAL:
            fsm->current_period_s = 5U;
            fsm->use_burst_ch_b   = true;
            break;
        case FSM_S3_ACCEL:
            fsm->current_period_s = 60U;
            fsm->use_burst_ch_b   = true;
            break;
        case FSM_S2_CREEP:
            fsm->current_period_s = 600U;
            fsm->use_burst_ch_b   = false;
            break;
        case FSM_S0_SLEEP:
        default:
            fsm->state            = FSM_S0_SLEEP;
            fsm->current_period_s = 3600U;
            fsm->use_burst_ch_b   = false;
            break;
    }
}

xf_msg_type_t xf_fsm_step(xf_adaptive_fsm_t *fsm,
                          float vel_mm_d,
                          uint32_t dt_elapsed_s,
                          bool micro_swarm,
                          const xf_judge_window_result_t *win_res) {
    if (fsm == NULL) {
        return XF_MSG_HEARTBEAT;
    }

    /* 1. Handle immediate wakeup window classification events first */
    if (win_res != NULL) {
        if (win_res->event_class == EVT_BLAST_IMPULSE) {
            /* Suppress frequency escalation! Increment counter and send lightweight blast digest */
            fsm->blast_reject_count++;
            return XF_MSG_BLAST_DIGEST;
        }
        if (win_res->event_class == EVT_QUIET_NOISE) {
            return (xf_msg_type_t)0; /* Return directly to Stop2 sleep, zero RF energy wasted */
        }
        if (win_res->event_class == EVT_WIRE_BREAK_CRITICAL) {
            fsm->warn_level = XF_WARN_RED_CRITICAL;
            apply_tier_schedule(fsm, FSM_S4_CRITICAL);
            return XF_MSG_WIRE_BREAK_ALERT;
        }
        if (win_res->event_class == EVT_WIRE_BREAK_EXTERNAL) {
            /* Keep current deformation warning level, report physical wire maintenance event */
            fsm->use_burst_ch_b = true;
            return XF_MSG_WIRE_BREAK_ALERT;
        }
        /* EVT_BLAST_INDUCED_SLIP or EVT_REAL_SHEAR_CREEP falls through to dynamic kinematics */
    }

    /* 2. Compute Improved Tangent Angle & Rain-Tightened Dynamic Thresholds */
    float k_rain = (fsm->rain_factor >= 0.80f && fsm->rain_factor <= 1.0f) ? fsm->rain_factor : 1.0f;
    float abs_v  = fabsf(vel_mm_d);
    float T_deg  = xf_compute_improved_tangent_deg(abs_v, fsm->ref_creep_vel_mm_d);
    fsm->last_tangent_deg = T_deg;

    /* Standard SKLGP Tangent Angle boundaries (45 / 75 / 80 / 85 deg) scaled by rain factor */
    float th_T_red    = 85.0f * k_rain;
    float th_T_orange = 80.0f * k_rain;
    float th_T_yellow = 70.0f * k_rain;
    float th_v_red    = 100.0f * k_rain; /* Panjiang Hengpu hit 526~987 mm/d -> instant Red/Orange */
    float th_v_orange = 25.0f  * k_rain;
    float th_v_yellow = 5.0f   * k_rain;

    bool blast_slip = (win_res != NULL && win_res->event_class == EVT_BLAST_INDUCED_SLIP);

    /* 3. Dual-Mechanism Warning Determination (Soil Creep Tangent + Karst Brittle Micro-Swarm) */
    if (T_deg >= th_T_red || abs_v >= th_v_red || (micro_swarm && abs_v >= th_v_orange)) {
        fsm->warn_level    = XF_WARN_RED_CRITICAL;
        fsm->quiet_accum_s = 0U;
        apply_tier_schedule(fsm, FSM_S4_CRITICAL);
        return XF_MSG_CRITICAL_BURST;
    }

    if (T_deg >= th_T_orange || abs_v >= th_v_orange || blast_slip || (micro_swarm && abs_v >= th_v_yellow)) {
        fsm->warn_level    = XF_WARN_ORANGE_ALERT;
        fsm->quiet_accum_s = 0U;
        apply_tier_schedule(fsm, FSM_S3_ACCEL);
        return XF_MSG_CREEP_DATA;
    }

    if (T_deg >= th_T_yellow || abs_v >= th_v_yellow || micro_swarm) {
        fsm->warn_level    = (T_deg >= 45.0f) ? XF_WARN_YELLOW_CAUTION : XF_WARN_BLUE_ATTENTION;
        fsm->quiet_accum_s = 0U;
        apply_tier_schedule(fsm, FSM_S2_CREEP);
        return XF_MSG_CREEP_DATA;
    }

    /* 4. Hysteresis De-escalation (prevent flapping right after brief slowdown) */
    fsm->quiet_accum_s += dt_elapsed_s;
    if (fsm->state != FSM_S0_SLEEP) {
        if (fsm->quiet_accum_s >= 43200U) { /* 12 hours of sustained stability (< 2 mm/d) */
            fsm->warn_level = XF_WARN_NORMAL;
            apply_tier_schedule(fsm, FSM_S0_SLEEP);
        } else {
            return XF_MSG_CREEP_DATA;
        }
    } else {
        fsm->warn_level = XF_WARN_NORMAL;
    }

    return XF_MSG_HEARTBEAT;
}
