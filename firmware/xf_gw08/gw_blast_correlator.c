/**
 * @file gw_blast_correlator.c
 * @brief V2.0 Layer-2 Relative tx_delay_ms Blast Veto, Two-Sided Median BLAST_STEP,
 *        Post-Blast Single-Sided CUSUM, Edge Rainfall Ring & Offline 120dB Siren Circuit-Breaker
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

static uint32_t abs_diff_u32(uint32_t a, uint32_t b) {
    return (a >= b) ? (a - b) : (b - a);
}

static uint64_t abs_diff_u64(uint64_t a, uint64_t b) {
    return (a >= b) ? (a - b) : (b - a);
}

static int32_t abs_i32(int32_t v) {
    return (v >= 0) ? v : -v;
}

static int32_t median_of_upto3(const int32_t vals[3], uint8_t count) {
    if (count == 0U) {
        return 0;
    }
    if (count == 1U) {
        return vals[0];
    }
    if (count == 2U) {
        return (vals[0] + vals[1]) / 2;
    }
    int32_t a = vals[0], b = vals[1], c = vals[2];
    if (a > b) { int32_t t = a; a = b; b = t; }
    if (b > c) { int32_t t = b; b = c; c = t; }
    if (a > b) { int32_t t = a; a = b; b = t; }
    return b;
}

static bool is_min_in_scheduled_blast_window(const gw_correlator_ctx_t *ctx, uint16_t min_of_day) {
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

/* ==================== LPTIM1 7-Day Hourly Edge Rainfall Ring ==================== */
void gw_correlator_record_rain_pulses(gw_correlator_ctx_t *ctx,
                                      uint32_t epoch_s,
                                      uint16_t tips_0p2mm) {
    if (ctx == NULL || epoch_s == 0U) {
        return;
    }
    uint32_t cur_hr = epoch_s / 3600UL;
    if (!ctx->rain_initialized) {
        ctx->rain_initialized = true;
        ctx->rain_latest_hour = cur_hr;
        memset(ctx->rain_hourly_tips, 0, sizeof(ctx->rain_hourly_tips));
    } else if (cur_hr > ctx->rain_latest_hour) {
        uint32_t diff = cur_hr - ctx->rain_latest_hour;
        if (diff >= GW_RAIN_HOURS_RING) {
            memset(ctx->rain_hourly_tips, 0, sizeof(ctx->rain_hourly_tips));
        } else {
            for (uint32_t h = ctx->rain_latest_hour + 1UL; h <= cur_hr; ++h) {
                ctx->rain_hourly_tips[h % GW_RAIN_HOURS_RING] = 0U;
            }
        }
        ctx->rain_latest_hour = cur_hr;
    }

    if (cur_hr + GW_RAIN_HOURS_RING > ctx->rain_latest_hour) {
        uint32_t idx = cur_hr % GW_RAIN_HOURS_RING;
        uint32_t sum = (uint32_t)ctx->rain_hourly_tips[idx] + (uint32_t)tips_0p2mm;
        ctx->rain_hourly_tips[idx] = (sum > 65535UL) ? 65535U : (uint16_t)sum;
    }
}

float gw_correlator_get_effective_rain_mm(const gw_correlator_ctx_t *ctx,
                                          uint32_t epoch_s,
                                          float *out_rain_1h_mm) {
    if (out_rain_1h_mm != NULL) {
        *out_rain_1h_mm = 0.0f;
    }
    if (ctx == NULL || !ctx->rain_initialized || epoch_s == 0U) {
        return 0.0f;
    }
    uint32_t cur_hr = epoch_s / 3600UL;
    if (cur_hr < ctx->rain_latest_hour) {
        cur_hr = ctx->rain_latest_hour;
    }
    if ((cur_hr - ctx->rain_latest_hour) >= GW_RAIN_HOURS_RING) {
        return 0.0f;
    }

    if (cur_hr == ctx->rain_latest_hour && out_rain_1h_mm != NULL) {
        *out_rain_1h_mm = (float)ctx->rain_hourly_tips[cur_hr % GW_RAIN_HOURS_RING] * 0.2f;
    }

    float r_e = 0.0f;
    float decay = 1.0f; /* K^0 = 1.0, K = 0.82 per day */
    for (uint8_t day = 0U; day < 7U; ++day) {
        uint32_t day_tips = 0UL;
        for (uint8_t h = 0U; h < 24U; ++h) {
            uint32_t offset = (uint32_t)day * 24UL + (uint32_t)h;
            if (cur_hr >= offset) {
                uint32_t target_hr = cur_hr - offset;
                if (target_hr <= ctx->rain_latest_hour &&
                    (ctx->rain_latest_hour - target_hr) < GW_RAIN_HOURS_RING) {
                    day_tips += (uint32_t)ctx->rain_hourly_tips[target_hr % GW_RAIN_HOURS_RING];
                }
            }
        }
        r_e += decay * ((float)day_tips * 0.2f);
        decay *= 0.82f;
    }
    return r_e;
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

static void arm_node_blast_settle(gw_node_state_t *ns) {
    if (ns == NULL || ns->awaiting_blast_settle) {
        return;
    }
    if (ns->pre_cnt > 0U) {
        ns->pre_blast_med_0p01mm = median_of_upto3(ns->pre_ring_0p01mm, ns->pre_cnt);
    } else {
        ns->pre_blast_med_0p01mm = ns->last_raw_crack_0p01mm;
    }
    ns->base_accum_before_blast_0p01mm = ns->accum_blast_step_0p01mm;
    ns->post_cnt                       = 0U;
    ns->step_locked                    = false;
    ns->cusum_pos_mm                   = 0.0f;
    ns->cusum_alerted                  = false;
    ns->post_blast_watch_left          = GW_POST_BLAST_WATCH_FRAMES;
    ns->awaiting_blast_settle          = true;
}

static bool shock_slots_match(const gw_shock_slot_t *a, const gw_shock_slot_t *b) {
    if (a == NULL || b == NULL || !a->valid || !b->valid) {
        return false;
    }
    if (a->has_rel_delay && b->has_rel_delay) {
        if (abs_diff_u64(a->est_evt_ms, b->est_evt_ms) <= (uint64_t)GW_BLAST_REL_SYNC_WINDOW_MS) {
            return true;
        }
        /* UART transparent E22 fallback arrival window (2.5-3.0 s) */
        if (abs_diff_u64(a->gw_rx_ms, b->gw_rx_ms) <= (uint64_t)GW_BLAST_UART_FALLBACK_WIN_MS) {
            return true;
        }
        return false;
    }
    if (!a->has_rel_delay && !b->has_rel_delay) {
        if (a->gw_rx_ms > 0ULL && b->gw_rx_ms > 0ULL &&
            abs_diff_u64(a->gw_rx_ms, b->gw_rx_ms) > 30000ULL) {
            return false;
        }
        return abs_diff_u32(a->trigger_ms_of_day, b->trigger_ms_of_day) <= GW_BLAST_SYNC_WINDOW_MS;
    }
    return false;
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

gw_corr_decision_t gw_correlator_ingest_frame_rx(gw_correlator_ctx_t *ctx,
                                                 uint32_t gw_rx_epoch_s,
                                                 uint32_t gw_rx_sub_ms,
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
    bool    is_wired  = ((frame_inout->ext_flags & XF_EXT_FLAG_WIRED_RS485_SRC) != 0U);

    gw_node_state_t *ns = find_or_alloc_node(ctx, frame_inout->node_id);

    /* 1. Priority #1: Wire-Break Physical Provenance -> Instant Single-Frame (<10ms) Siren! */
    if (frame_inout->msg_type == XF_MSG_WIRE_BREAK_ALERT || wire_brk) {
        bool had_prior_vel = (ns != NULL && ns->last_valid_vel_0p1mm_d >= GW_PRE_SNAP_VEL_TH_0P1MM_D);
        if (pre_creep || had_prior_vel || warn_lvl == XF_WARN_RED_CRITICAL) {
            ctx->siren_latched_on = true;
            if (out_pulse_siren != NULL) {
                *out_pulse_siren = true;
            }
            return GW_DECISION_CRITICAL_EVACUATE;
        }
        return GW_DECISION_MAINTENANCE_WIRE_CUT;
    }

    /* 2. Priority #2: Multi-Node Blast Spatial-Temporal Veto (Relative tx_delay_ms + UART fallback + Legacy) */
    if (frame_inout->msg_type == XF_MSG_BLAST_DIGEST) {
        uint64_t rx_ms     = (uint64_t)gw_rx_epoch_s * 1000ULL + (uint64_t)(gw_rx_sub_ms % 1000UL);
        uint32_t rel_delay = 0UL;
        bool     has_rel   = xf_extract_rel_tx_delay_ms(frame_inout, &rel_delay);
        uint64_t est_evt   = (has_rel && rx_ms >= (uint64_t)rel_delay) ? (rx_ms - (uint64_t)rel_delay) : 0ULL;

        gw_shock_slot_t cur_slot;
        cur_slot.gw_rx_ms          = rx_ms;
        cur_slot.est_evt_ms        = est_evt;
        cur_slot.trigger_ms_of_day = frame_inout->trigger_ms_of_day;
        cur_slot.node_id           = frame_inout->node_id;
        cur_slot.pga_mg            = frame_inout->pga_mg;
        cur_slot.msg_type          = frame_inout->msg_type;
        cur_slot.warn_level        = warn_lvl;
        cur_slot.has_rel_delay     = has_rel;
        cur_slot.valid             = true;

        ctx->ring[ctx->write_idx % GW_BLAST_RING_CAP] = cur_slot;
        ctx->write_idx = (uint8_t)((ctx->write_idx + 1U) % GW_BLAST_RING_CAP);

        /* Count distinct matching peer nodes (deduplicate by node_id) */
        uint16_t matched_ids[GW_BLAST_RING_CAP];
        uint8_t  matched_cnt = 0U;
        for (uint8_t i = 0U; i < GW_BLAST_RING_CAP; ++i) {
            const gw_shock_slot_t *other = &ctx->ring[i];
            if (other->valid && other->node_id != frame_inout->node_id && shock_slots_match(&cur_slot, other)) {
                bool seen = false;
                for (uint8_t m = 0U; m < matched_cnt; ++m) {
                    if (matched_ids[m] == other->node_id) {
                        seen = true;
                        break;
                    }
                }
                if (!seen && matched_cnt < GW_BLAST_RING_CAP) {
                    matched_ids[matched_cnt++] = other->node_id;
                }
            }
        }
        uint8_t distinct_sync_nodes = (uint8_t)(1U + matched_cnt);

        /* Scheduled blast window check: NEVER misinterpret relative tx_delay_ms as UTC time-of-day! */
        uint16_t min_of_day = has_rel
                                  ? (uint16_t)((gw_rx_epoch_s / 60UL) % 1440UL)
                                  : (uint16_t)((frame_inout->trigger_ms_of_day / 60000UL) % 1440UL);
        bool sched_blast = is_min_in_scheduled_blast_window(ctx, min_of_day) &&
                           (frame_inout->decay_ratio_pct >= 75U && frame_inout->decay_ratio_pct <= 100U);

        if (distinct_sync_nodes >= 2U || sched_blast) {
            ctx->confirmed_blast_events++;
            for (uint8_t m = 0U; m < matched_cnt; ++m) {
                arm_node_blast_settle(find_or_alloc_node(ctx, matched_ids[m]));
            }
            arm_node_blast_settle(ns);
            return GW_DECISION_CONFIRMED_MINE_BLAST;
        }
        return GW_DECISION_SINGLE_TRANSIENT;
    }

    /* 3. Two-Sided 3-Frame Median `BLAST_STEP` Stripping + Post-Blast Single-Sided `CUSUM` */
    if (ns != NULL) {
        if (ns->awaiting_blast_settle && !ns->step_locked) {
            if (ns->post_cnt == 0U) {
                int32_t cand_step = frame_inout->crack_0p01mm - ns->pre_blast_med_0p01mm;
                int32_t abs_step  = abs_i32(cand_step);
                if (abs_step >= GW_BLAST_STEP_MIN_0P01MM && abs_step <= GW_BLAST_STEP_MAX_0P01MM &&
                    node_fsm <= 1U && warn_lvl >= XF_WARN_YELLOW_CAUTION) {
                    ns->post_ring_0p01mm[0]     = frame_inout->crack_0p01mm;
                    ns->post_cnt                = 1U;
                    ns->accum_blast_step_0p01mm = ns->base_accum_before_blast_0p01mm + cand_step;
                    ns->prev_comp_crack_0p01mm  = frame_inout->crack_0p01mm - ns->accum_blast_step_0p01mm;
                    ctx->compensated_step_events++;

                    frame_inout->vel_0p1mm_d = 0;
                    frame_inout->ext_flags  |= XF_EXT_FLAG_BLAST_STEP_COMP;
                    xf_pack_uplink_frame(frame_inout);
                } else {
                    ns->awaiting_blast_settle = false;
                    ns->step_locked           = true;
                    ns->post_blast_watch_left = 0U;
                }
            } else {
                /* Post-blast frames 2 & 3: refine exact 3-frame median if stationary jitter (<= 0.03 mm);
                 * if monotonic creep (> 0.03 mm) appears, lock initial step immediately & feed CUSUM! */
                bool stationary_jitter = (abs_i32(frame_inout->crack_0p01mm - ns->post_ring_0p01mm[0]) <= 3);
                if (stationary_jitter && ns->post_cnt < 3U) {
                    ns->post_ring_0p01mm[ns->post_cnt++] = frame_inout->crack_0p01mm;
                    int32_t post_med = median_of_upto3(ns->post_ring_0p01mm, ns->post_cnt);
                    ns->accum_blast_step_0p01mm =
                        ns->base_accum_before_blast_0p01mm + (post_med - ns->pre_blast_med_0p01mm);
                    ns->prev_comp_crack_0p01mm = frame_inout->crack_0p01mm - ns->accum_blast_step_0p01mm;
                    frame_inout->vel_0p1mm_d   = 0;
                    frame_inout->ext_flags    |= XF_EXT_FLAG_BLAST_STEP_COMP;
                    xf_pack_uplink_frame(frame_inout);
                    if (ns->post_cnt >= 3U) {
                        ns->step_locked           = true;
                        ns->awaiting_blast_settle = false;
                    }
                } else {
                    ns->step_locked           = true;
                    ns->awaiting_blast_settle = false;
                }
            }
        }

        /* Run post-blast single-sided CUSUM on step-stripped increments once initial step is locked */
        if (ns->post_blast_watch_left > 0U && ns->post_cnt >= 1U && ns->step_locked) {
            int32_t comp_crack = frame_inout->crack_0p01mm - ns->accum_blast_step_0p01mm;
            float   d_mm       = (float)(comp_crack - ns->prev_comp_crack_0p01mm) / 100.0f;
            ns->prev_comp_crack_0p01mm = comp_crack;

            float dt_min = 1.0f;
            if (ns->last_sample_epoch_s > 0U && gw_rx_epoch_s > ns->last_sample_epoch_s) {
                dt_min = (float)(gw_rx_epoch_s - ns->last_sample_epoch_s) / 60.0f;
            }
            if (dt_min < 0.1f) {
                dt_min = 0.1f;
            } else if (dt_min > 30.0f) {
                dt_min = 30.0f;
            }

            float c_next = ns->cusum_pos_mm + d_mm - (GW_POST_BLAST_CUSUM_SLACK_MM_M * dt_min);
            ns->cusum_pos_mm = (c_next > 0.0f) ? c_next : 0.0f;
            ns->post_blast_watch_left--;

            if (ns->cusum_pos_mm >= GW_POST_BLAST_CUSUM_TH_MM) {
                ns->cusum_alerted = true;
            }
        }

        /* Update pre-blast 3-frame median ring only outside active blast settle/watch windows */
        if (!ns->awaiting_blast_settle && ns->post_blast_watch_left == 0U) {
            ns->pre_ring_0p01mm[ns->pre_wr] = frame_inout->crack_0p01mm;
            ns->pre_wr = (uint8_t)((ns->pre_wr + 1U) % 3U);
            if (ns->pre_cnt < 3U) {
                ns->pre_cnt++;
            }
        }

        if (!ns->tilt_init) {
            ns->base_tilt_x_0p01deg = frame_inout->tilt_x_0p01deg;
            ns->base_tilt_y_0p01deg = frame_inout->tilt_y_0p01deg;
            ns->tilt_init           = true;
        }

        ns->last_raw_crack_0p01mm  = frame_inout->crack_0p01mm;
        ns->last_valid_vel_0p1mm_d = frame_inout->vel_0p1mm_d;
        ns->last_is_wired          = is_wired;
        if (gw_rx_epoch_s > 0U) {
            ns->last_sample_epoch_s = gw_rx_epoch_s;
        }
    }

    if (node_fsm > ctx->highest_node_fsm) {
        ctx->highest_node_fsm = node_fsm;
    }

    /* 4. Offline 120 dB Siren Circuit-Breaker (Multi-Source Voting + 2-Frame Debounce + Dual-Modal Backstop) */
    bool is_high_alert = (warn_lvl == XF_WARN_RED_CRITICAL ||
                          warn_lvl == XF_WARN_ORANGE_ALERT ||
                          frame_inout->msg_type == XF_MSG_CRITICAL_BURST);

    if (is_high_alert && ns != NULL) {
        if (ns->consec_red_orange_frames < 255U) {
            ns->consec_red_orange_frames++;
        }
        ns->last_alert_epoch_s = gw_rx_epoch_s;

        uint8_t distinct_alert_nodes = 0U;
        for (uint8_t i = 0U; i < GW_MAX_TRACKED_NODES; ++i) {
            const gw_node_state_t *other = &ctx->nodes[i];
            if (other->active && other->consec_red_orange_frames >= 1U) {
                bool fresh = (gw_rx_epoch_s == 0U || other->last_alert_epoch_s == 0U ||
                              abs_diff_u32(gw_rx_epoch_s, other->last_alert_epoch_s) <= 1800UL);
                if (fresh) {
                    distinct_alert_nodes++;
                }
            }
        }

        int32_t tilt_shift = abs_i32((int32_t)frame_inout->tilt_x_0p01deg - (int32_t)ns->base_tilt_x_0p01deg) +
                             abs_i32((int32_t)frame_inout->tilt_y_0p01deg - (int32_t)ns->base_tilt_y_0p01deg);
        bool tilt_active = (tilt_shift >= 15) ||
                           (abs_i32((int32_t)frame_inout->tilt_x_0p01deg) >= 25) ||
                           (abs_i32((int32_t)frame_inout->tilt_y_0p01deg) >= 25);

        /* Single-node extreme kinematic (>=500 mm/d, >=20 mm) + concurrent tilt/vibration/MS dual-modality */
        bool dual_modal_extreme = (abs_i32(frame_inout->vel_0p1mm_d) >= 5000) &&
                                  (abs_i32(frame_inout->crack_0p01mm) >= 2000) &&
                                  (tilt_active || frame_inout->pga_mg >= 35U || frame_inout->ms_event_cnt >= 8U);
        if (dual_modal_extreme) {
            if (ns->consec_dual_modal_frames < 255U) {
                ns->consec_dual_modal_frames++;
            }
        } else {
            ns->consec_dual_modal_frames = 0U;
        }

        bool multi_source_fire = (distinct_alert_nodes >= 2U && ns->consec_red_orange_frames >= 2U) ||
                                 (distinct_alert_nodes >= 2U && warn_lvl == XF_WARN_RED_CRITICAL);
        bool dual_modal_fire   = (ns->consec_dual_modal_frames >= 3U);

        if (multi_source_fire || dual_modal_fire) {
            ctx->siren_latched_on = true;
            if (out_pulse_siren != NULL) {
                *out_pulse_siren = true;
            }
            return GW_DECISION_CRITICAL_EVACUATE;
        }

        /* Single isolated node spike/non-extreme alert -> wake wired RS485 GNSS for cross-check, NO false siren */
        if (ctx->highest_node_fsm < 3U) {
            ctx->highest_node_fsm = 3U;
        }
        return GW_DECISION_ACTIVE_CREEP_WATCH;
    }

    if (ns != NULL) {
        ns->consec_red_orange_frames = 0U;
        ns->consec_dual_modal_frames = 0U;
        if (ns->cusum_alerted) {
            if (ctx->highest_node_fsm < 2U) {
                ctx->highest_node_fsm = 2U;
            }
            return GW_DECISION_ACTIVE_CREEP_WATCH;
        }
    }

    /* 5. Active Creep Watch vs Routine Telemetry */
    if (node_fsm >= 2U || warn_lvl <= XF_WARN_BLUE_ATTENTION) {
        return GW_DECISION_ACTIVE_CREEP_WATCH;
    }

    return GW_DECISION_NORMAL_TELEMETRY;
}

gw_corr_decision_t gw_correlator_ingest_frame(gw_correlator_ctx_t *ctx,
                                              uint32_t epoch_s,
                                              xf_lora_uplink_frame_t *frame_inout,
                                              bool *out_pulse_siren) {
    return gw_correlator_ingest_frame_rx(ctx, epoch_s, 0U, frame_inout, out_pulse_siren);
}

uint8_t gw_schedule_gnss_efuse(gw_correlator_ctx_t *ctx,
                               uint32_t utc_epoch_s,
                               float rain_1h_mm,
                               uint8_t configured_gnss_ports_mask) {
    if (ctx == NULL) {
        return configured_gnss_ports_mask;
    }
    float edge_rain_1h = 0.0f;
    float edge_r_e = gw_correlator_get_effective_rain_mm(ctx, utc_epoch_s, &edge_rain_1h);
    float eff_1h   = (rain_1h_mm > edge_rain_1h) ? rain_1h_mm : edge_rain_1h;

    if (ctx->highest_node_fsm >= 2U || eff_1h >= 10.0f || edge_r_e >= 50.0f || ctx->siren_latched_on) {
        ctx->gnss_efuse_mask = configured_gnss_ports_mask;
        return ctx->gnss_efuse_mask;
    }
    uint32_t phase_s = utc_epoch_s % 7200U;
    ctx->gnss_efuse_mask = (phase_s < 240U) ? configured_gnss_ports_mask : 0x00U;
    return ctx->gnss_efuse_mask;
}
