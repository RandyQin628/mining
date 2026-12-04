/**
 * @file gw_blast_correlator.c
 * @brief Layer-2 Multi-Node Blast Sync Veto, BLAST_STEP Stripper & Offline Siren Breaker
 */

#include "gw_blast_correlator.h"
#include <string.h>

void gw_correlator_init(gw_correlator_ctx_t *ctx) {
    if (ctx == NULL) {
        return;
    }
    memset(ctx, 0, sizeof(gw_correlator_ctx_t));
}

bool gw_correlator_set_blast_window(gw_correlator_ctx_t *ctx,
                                    uint8_t slot_idx,
                                    uint16_t start_min,
                                    uint16_t end_min,
                                    bool enabled) {
    if (ctx == NULL || slot_idx >= GW_MAX_BLAST_SCHED_WINDOWS || start_min > 1440U || end_min > 1440U) {
        return false;
    }
    ctx->sched_windows[slot_idx].start_min_of_day = start_min;
    ctx->sched_windows[slot_idx].end_min_of_day   = end_min;
    ctx->sched_windows[slot_idx].enabled          = enabled;
    return true;
}

static bool is_in_scheduled_blast_window(const gw_correlator_ctx_t *ctx, uint32_t trigger_ms_of_day) {
    uint16_t min_of_day = (uint16_t)((trigger_ms_of_day / 60000UL) % 1440UL);
    for (uint8_t i = 0U; i < GW_MAX_BLAST_SCHED_WINDOWS; ++i) {
        if (ctx->sched_windows[i].enabled) {
            uint16_t s = ctx->sched_windows[i].start_min_of_day;
            uint16_t e = ctx->sched_windows[i].end_min_of_day;
            if (min_of_day >= s && min_of_day <= e) {
                return true;
            }
        }
    }
    return false;
}

static uint32_t abs_diff_u32(uint32_t a, uint32_t b) {
    return (a >= b) ? (a - b) : (b - a);
}

static int32_t abs_i32(int32_t v) {
    return (v >= 0) ? v : -v;
}

static gw_node_state_t *find_or_alloc_node(gw_correlator_ctx_t *ctx, uint16_t node_id) {
    gw_node_state_t *free_slot = NULL;
    for (uint8_t i = 0U; i < GW_MAX_TRACKED_NODES; ++i) {
        if (ctx->nodes[i].active && ctx->nodes[i].node_id == node_id) {
            return &ctx->nodes[i];
        }
        if (!ctx->nodes[i].active && free_slot == NULL) {
            free_slot = &ctx->nodes[i];
        }
    }
    if (free_slot != NULL) {
        memset(free_slot, 0, sizeof(gw_node_state_t));
        free_slot->active  = true;
        free_slot->node_id = node_id;
    }
    return free_slot;
}

static void mark_sync_nodes_awaiting_settle(gw_correlator_ctx_t *ctx, uint32_t ref_ms) {
    for (uint8_t i = 0U; i < GW_BLAST_RING_CAP; ++i) {
        if (ctx->ring[i].valid && abs_diff_u32(ctx->ring[i].trigger_ms_of_day, ref_ms) <= GW_BLAST_SYNC_WINDOW_MS) {
            gw_node_state_t *ns = find_or_alloc_node(ctx, ctx->ring[i].node_id);
            if (ns != NULL) {
                ns->awaiting_blast_settle = true;
            }
        }
    }
}

int32_t gw_correlator_get_node_blast_step_0p01mm(const gw_correlator_ctx_t *ctx, uint16_t node_id) {
    if (ctx == NULL) {
        return 0;
    }
    for (uint8_t i = 0U; i < GW_MAX_TRACKED_NODES; ++i) {
        if (ctx->nodes[i].active && ctx->nodes[i].node_id == node_id) {
            return ctx->nodes[i].accum_blast_step_0p01mm;
        }
    }
    return 0;
}

gw_corr_decision_t gw_correlator_ingest_frame(gw_correlator_ctx_t *ctx,
                                              uint32_t epoch_s,
                                              xf_lora_uplink_frame_t *frame_inout,
                                              bool *out_pulse_siren) {
    if (out_pulse_siren != NULL) {
        *out_pulse_siren = false;
    }
    if (ctx == NULL || frame_inout == NULL || !xf_verify_uplink_frame(frame_inout)) {
        return GW_DECISION_NORMAL_TELEMETRY;
    }

    uint8_t node_fsm  = (uint8_t)(frame_inout->state_flags & 0x07U);
    bool    wire_brk  = ((frame_inout->state_flags & (1U << 3)) != 0U);
    uint8_t warn_lvl  = (uint8_t)((frame_inout->state_flags >> 5) & 0x07U);
    bool    pre_creep = ((frame_inout->ext_flags & XF_EXT_FLAG_PRE_SNAP_CREEP) != 0U);

    gw_node_state_t *ns = find_or_alloc_node(ctx, frame_inout->node_id);

    /* 1. Handle Wire-Break with Physical Pre-Snap Creep Provenance (NO bogus host-tilt prerequisite!) */
    if (frame_inout->msg_type == XF_MSG_WIRE_BREAK_ALERT || wire_brk) {
        bool had_prior_vel = (ns != NULL && ns->last_valid_vel_0p1mm_d >= GW_PRE_SNAP_VEL_TH_0P1MM_D);
        if (pre_creep || had_prior_vel || warn_lvl == XF_WARN_RED_CRITICAL) {
            ctx->siren_latched_on = true;
            if (out_pulse_siren != NULL) {
                *out_pulse_siren = true;
            }
            return GW_DECISION_CRITICAL_EVACUATE;
        }
        /* Dead-flat quiescent wire suddenly snapped (animal / rock hit / mower) -> ops ticket only! */
        return GW_DECISION_MAINTENANCE_WIRE_CUT;
    }

    /* 2. Multi-Node +-250ms Blast Spatial-Temporal Veto */
    if (frame_inout->msg_type == XF_MSG_BLAST_DIGEST) {
        if (ns != NULL && !ns->awaiting_blast_settle) {
            ns->pre_blast_crack_0p01mm = ns->last_raw_crack_0p01mm;
        }

        gw_shock_slot_t *slot   = &ctx->ring[ctx->write_idx % GW_BLAST_RING_CAP];
        slot->node_id           = frame_inout->node_id;
        slot->trigger_ms_of_day = frame_inout->trigger_ms_of_day;
        slot->pga_mg            = frame_inout->pga_mg;
        slot->msg_type          = frame_inout->msg_type;
        slot->warn_level        = warn_lvl;
        slot->valid             = true;
        ctx->write_idx          = (uint8_t)((ctx->write_idx + 1U) % GW_BLAST_RING_CAP);

        uint8_t distinct_sync_nodes = 1U;
        for (uint8_t i = 0U; i < GW_BLAST_RING_CAP; ++i) {
            const gw_shock_slot_t *other = &ctx->ring[i];
            if (other->valid && other->node_id != frame_inout->node_id) {
                uint32_t dt = abs_diff_u32(frame_inout->trigger_ms_of_day, other->trigger_ms_of_day);
                if (dt <= GW_BLAST_SYNC_WINDOW_MS) {
                    ++distinct_sync_nodes;
                }
            }
        }

        bool sched_blast = is_in_scheduled_blast_window(ctx, frame_inout->trigger_ms_of_day) &&
                           (frame_inout->decay_ratio_pct >= 75U && frame_inout->decay_ratio_pct <= 100U);

        if (distinct_sync_nodes >= 2U || sched_blast) {
            ctx->confirmed_blast_events++;
            mark_sync_nodes_awaiting_settle(ctx, frame_inout->trigger_ms_of_day);
            if (ns != NULL) {
                ns->awaiting_blast_settle = true;
            }
            return GW_DECISION_CONFIRMED_MINE_BLAST;
        }
        return GW_DECISION_SINGLE_TRANSIENT;
    }

    /* 3. Post-Blast Permanent Loosening Offset (`BLAST_STEP`) Evaluation & Velocity Compensation */
    if (ns != NULL && ns->awaiting_blast_settle) {
        int32_t step_0p01mm = frame_inout->crack_0p01mm - ns->pre_blast_crack_0p01mm;
        int32_t abs_step    = abs_i32(step_0p01mm);
        ns->awaiting_blast_settle = false;

        /* If blast shook loose a 0.50..5.00 mm permanent step AND node is NOT actively creeping afterward:
         * strip this step from differential velocity so finite-difference derivative doesn't spike falsely! */
        if (abs_step >= GW_BLAST_STEP_MIN_0P01MM && abs_step <= GW_BLAST_STEP_MAX_0P01MM &&
            node_fsm <= 1U && warn_lvl >= XF_WARN_YELLOW_CAUTION) {
            ns->accum_blast_step_0p01mm += step_0p01mm;
            ctx->compensated_step_events++;

            if (ns->last_sample_epoch_s > 0U && epoch_s > ns->last_sample_epoch_s) {
                uint32_t dt_s = epoch_s - ns->last_sample_epoch_s;
                int32_t net_delta_0p01mm = (frame_inout->crack_0p01mm - step_0p01mm) - ns->last_raw_crack_0p01mm;
                /* Convert (0.01 mm / dt_s) -> (0.1 mm / day): * 86400 / 10 = * 8640 / dt_s */
                int64_t comp_vel = ((int64_t)net_delta_0p01mm * 8640LL) / (int64_t)dt_s;
                frame_inout->vel_0p1mm_d = (int32_t)comp_vel;
            } else {
                frame_inout->vel_0p1mm_d = 0;
            }
            frame_inout->ext_flags |= XF_EXT_FLAG_BLAST_STEP_COMP;
            xf_pack_uplink_frame(frame_inout); /* Re-seal CRC16 after updating compensated velocity & flag */
        }
    }

    /* Update per-node baseline history */
    if (ns != NULL) {
        ns->last_raw_crack_0p01mm  = frame_inout->crack_0p01mm;
        ns->last_valid_vel_0p1mm_d = frame_inout->vel_0p1mm_d;
        if (epoch_s > 0U) {
            ns->last_sample_epoch_s = epoch_s;
        }
    }

    if (node_fsm > ctx->highest_node_fsm) {
        ctx->highest_node_fsm = node_fsm;
    }

    /* 4. Immediate Life-Safety Check (Non-blast Red/Orange or Critical Burst) */
    if (warn_lvl == XF_WARN_RED_CRITICAL || warn_lvl == XF_WARN_ORANGE_ALERT ||
        frame_inout->msg_type == XF_MSG_CRITICAL_BURST) {
        ctx->siren_latched_on = true;
        if (out_pulse_siren != NULL) {
            *out_pulse_siren = true;
        }
        return GW_DECISION_CRITICAL_EVACUATE;
    }

    /* 5. Active Creep Watch vs Routine Telemetry */
    if (node_fsm >= 2U || warn_lvl <= XF_WARN_BLUE_ATTENTION) {
        return GW_DECISION_ACTIVE_CREEP_WATCH;
    }

    return GW_DECISION_NORMAL_TELEMETRY;
}

uint8_t gw_schedule_gnss_efuse(gw_correlator_ctx_t *ctx,
                               uint32_t utc_epoch_s,
                               float rain_1h_mm,
                               uint8_t configured_gnss_ports_mask) {
    if (ctx == NULL) {
        return configured_gnss_ports_mask;
    }
    if (ctx->highest_node_fsm >= 2U || rain_1h_mm >= 10.0f || ctx->siren_latched_on) {
        ctx->gnss_efuse_mask = configured_gnss_ports_mask;
        return ctx->gnss_efuse_mask;
    }
    uint32_t phase_s = utc_epoch_s % 7200U;
    ctx->gnss_efuse_mask = (phase_s < 240U) ? configured_gnss_ports_mask : 0x00U;
    return ctx->gnss_efuse_mask;
}
