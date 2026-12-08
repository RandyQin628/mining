/**
 * @file gw_flash_spooler.c
 * @brief Dual-Priority Offline Spooler with Mandatory Cloud Application-Layer ACK Two-Phase Commit
 */

#include "gw_flash_spooler.h"
#include <string.h>
#include <stdio.h>

void gw_spooler_init(gw_spooler_t *sp) {
    if (sp == NULL) {
        return;
    }
    memset(sp, 0, sizeof(gw_spooler_t));
    sp->next_msg_id = 10001UL;
}

uint32_t gw_spooler_enqueue(gw_spooler_t *sp,
                            uint32_t collect_epoch_s,
                            const xf_lora_uplink_frame_t *frame,
                            bool is_urgent) {
    if (sp == NULL || frame == NULL) {
        return 0UL;
    }

    gw_spool_record_t rec;
    rec.msg_id          = sp->next_msg_id++;
    rec.collect_epoch_s = collect_epoch_s;
    rec.raw_frame       = *frame;
    rec.is_urgent       = is_urgent;
    rec.tx_attempts     = 0U;

    if (is_urgent) {
        if (sp->u_count == GW_URGENT_QUEUE_CAP) {
            /* If urgent ring overflows during multi-day total blackout, advance head & clear stale inflight */
            if (sp->inflight_is_urgent && sp->urgent_ring[sp->u_head].msg_id == sp->inflight_msg_id) {
                sp->inflight_msg_id = 0UL;
            }
            sp->u_head = (uint16_t)((sp->u_head + 1U) % GW_URGENT_QUEUE_CAP);
            sp->u_count--;
        }
        sp->urgent_ring[sp->u_tail] = rec;
        sp->u_tail = (uint16_t)((sp->u_tail + 1U) % GW_URGENT_QUEUE_CAP);
        sp->u_count++;

        /* Preemption rule: if a history packet was awaiting ACK when a new Red/Orange urgent alarm arrives,
         * allow urgent alarm to preempt on next checkout! History packet remains intact in hist_ring. */
        if (sp->inflight_msg_id != 0UL && !sp->inflight_is_urgent) {
            sp->inflight_msg_id = 0UL;
        }
    } else {
        if (sp->h_count == GW_HISTORY_QUEUE_CAP) {
            if (!sp->inflight_is_urgent && sp->hist_ring[sp->h_head].msg_id == sp->inflight_msg_id) {
                sp->inflight_msg_id = 0UL;
            }
            sp->h_head = (uint16_t)((sp->h_head + 1U) % GW_HISTORY_QUEUE_CAP);
            sp->h_count--;
        }
        sp->hist_ring[sp->h_tail] = rec;
        sp->h_tail = (uint16_t)((sp->h_tail + 1U) % GW_HISTORY_QUEUE_CAP);
        sp->h_count++;
    }

    sp->total_pushed++;
    return rec.msg_id;
}

bool gw_spooler_peek_next(const gw_spooler_t *sp, gw_spool_record_t *out_rec) {
    if (sp == NULL || out_rec == NULL) {
        return false;
    }
    if (sp->u_count > 0U) {
        *out_rec = sp->urgent_ring[sp->u_head];
        return true;
    }
    if (sp->h_count > 0U) {
        *out_rec = sp->hist_ring[sp->h_head];
        return true;
    }
    return false;
}

bool gw_spooler_checkout_for_tx(gw_spooler_t *sp, uint32_t now_ms, gw_spool_record_t *out_rec) {
    if (sp == NULL || out_rec == NULL) {
        return false;
    }

    if (sp->inflight_msg_id != 0UL) {
        uint32_t elapsed = now_ms - sp->inflight_sent_ms;
        if (elapsed < GW_CLOUD_ACK_TIMEOUT_MS) {
            return false; /* Still waiting for Cloud App-Layer ACK; do not pop or duplicate yet */
        }
        /* Timeout without Cloud ACK (e.g. E840-TTL transparent UART dropped packet while 4G offline)! */
        sp->unacked_retransmits++;
        sp->inflight_msg_id = 0UL;
    }

    gw_spool_record_t *target = NULL;
    if (sp->u_count > 0U) {
        target = &sp->urgent_ring[sp->u_head];
        sp->inflight_is_urgent = true;
    } else if (sp->h_count > 0U) {
        target = &sp->hist_ring[sp->h_head];
        sp->inflight_is_urgent = false;
    } else {
        return false;
    }

    if (target->tx_attempts < 255U) {
        target->tx_attempts++;
    }
    sp->inflight_msg_id  = target->msg_id;
    sp->inflight_sent_ms = now_ms;
    *out_rec             = *target;
    return true;
}

bool gw_spooler_commit_cloud_ack(gw_spooler_t *sp, const xf_cloud_ack_t *ack) {
    if (sp == NULL || ack == NULL || !ack->status_ok || ack->acked_msg_id == 0UL) {
        return false;
    }

    /* Check Urgent queue head first */
    if (sp->u_count > 0U && sp->urgent_ring[sp->u_head].msg_id == ack->acked_msg_id) {
        sp->u_head = (uint16_t)((sp->u_head + 1U) % GW_URGENT_QUEUE_CAP);
        sp->u_count--;
        sp->total_acked++;
        if (sp->inflight_msg_id == ack->acked_msg_id) {
            sp->inflight_msg_id = 0UL;
        }
        return true;
    }

    /* Check History queue head */
    if (sp->h_count > 0U && sp->hist_ring[sp->h_head].msg_id == ack->acked_msg_id) {
        sp->h_head = (uint16_t)((sp->h_head + 1U) % GW_HISTORY_QUEUE_CAP);
        sp->h_count--;
        sp->total_acked++;
        if (sp->inflight_msg_id == ack->acked_msg_id) {
            sp->inflight_msg_id = 0UL;
        }
        return true;
    }

    return false; /* Stale/mismatched msg_id -> refuse to delete anything! */
}

static const char *map_warn_to_ka59_str(uint8_t dzt_warn) {
    switch (dzt_warn) {
        case XF_WARN_RED_CRITICAL:   return "RED";
        case XF_WARN_ORANGE_ALERT:   return "ORANGE";
        case XF_WARN_YELLOW_CAUTION: return "YELLOW";
        case XF_WARN_BLUE_ATTENTION: return "BLUE";
        default:                     return "NORMAL";
    }
}

size_t gw_format_ka59_json(const char *mine_code,
                           const char *slope_partition,
                           const gw_spool_record_t *rec,
                           uint32_t now_epoch_s,
                           char *json_out,
                           size_t json_out_cap) {
    if (mine_code == NULL || slope_partition == NULL || rec == NULL || json_out == NULL || json_out_cap < 320U) {
        return 0U;
    }

    /* Strict anti-clock-inversion guard: collect_time <= upload_time */
    uint32_t safe_collect_s = rec->collect_epoch_s;
    uint32_t safe_upload_s  = (now_epoch_s >= safe_collect_s) ? now_epoch_s : safe_collect_s;

    const xf_lora_uplink_frame_t *f = &rec->raw_frame;
    uint8_t warn_lvl   = (uint8_t)((f->state_flags >> 5) & 0x07U);
    uint8_t fsm_st     = (uint8_t)(f->state_flags & 0x07U);
    bool    wire_brk   = ((f->state_flags & (1U << 3)) != 0U);
    bool    step_comp  = ((f->ext_flags & XF_EXT_FLAG_BLAST_STEP_COMP) != 0U);
    bool    env_sag    = ((f->ext_flags & XF_EXT_FLAG_ENV_SAG_SUSPECT) != 0U);

    double crack_mm = (double)f->crack_0p01mm / 100.0;
    double vel_mm_d = (double)f->vel_0p1mm_d  / 10.0;
    double tilt_x   = (double)f->tilt_x_0p01deg / 100.0;
    double tilt_y   = (double)f->tilt_y_0p01deg / 100.0;
    double dom_hz   = (double)xf_decode_dom_freq_hz(f);
    double vbat_v   = (double)f->vbat_0p1v / 10.0;
    int    decay_v  = (f->decay_ratio_pct == XF_DECAY_RATIO_NA) ? -1 : (int)f->decay_ratio_pct;

    int written = snprintf(
        json_out,
        json_out_cap,
        "{"
        "\"msg_id\":%lu,"
        "\"ack_req\":true,"
        "\"proto_ver\":\"1.1\","
        "\"mine_code\":\"%s\","
        "\"slope_code\":\"%s%s01\","
        "\"point_code\":\"%s%s01LF%03u\","
        "\"monitor_type\":\"LF\","
        "\"crack_width\":%.2f,"
        "\"crack_velocity\":%.1f,"
        "\"tilt_x\":%.2f,"
        "\"tilt_y\":%.2f,"
        "\"pga_mg\":%u,"
        "\"natural_freq_hz\":%.1f,"
        "\"decay_ratio_pct\":%d,"
        "\"ms_event_cnt\":%u,"
        "\"blast_step_compensated\":%s,"
        "\"env_sag_suspect\":%s,"
        "\"alarm_level\":\"%s\","
        "\"wire_break\":%s,"
        "\"fsm_tier\":%u,"
        "\"battery_v\":%.1f,"
        "\"blast_suppressed\":%u,"
        "\"tx_attempt\":%u,"
        "\"collect_epoch\":%lu,"
        "\"upload_epoch\":%lu"
        "}",
        (unsigned long)rec->msg_id,
        mine_code,
        mine_code, slope_partition,
        mine_code, slope_partition, (unsigned)(f->node_id & 0x3FFU),
        crack_mm,
        vel_mm_d,
        tilt_x,
        tilt_y,
        (unsigned)f->pga_mg,
        dom_hz,
        decay_v,
        (unsigned)f->ms_event_cnt,
        step_comp ? "true" : "false",
        env_sag ? "true" : "false",
        map_warn_to_ka59_str(warn_lvl),
        wire_brk ? "true" : "false",
        (unsigned)fsm_st,
        vbat_v,
        (unsigned)f->blast_reject_cnt,
        (unsigned)rec->tx_attempts,
        (unsigned long)safe_collect_s,
        (unsigned long)safe_upload_s
    );

    if (written < 0 || (size_t)written >= json_out_cap) {
        return 0U;
    }
    return (size_t)written;
}
