/**
 * @file gw_flash_spooler.h
 * @brief Power-Loss-Safe Dual-Priority Offline Spooler with Mandatory Cloud App-Layer ACK Two-Phase Commit
 *
 * Hard Constraint Enforced:
 *   - `gw_spooler_peek_next()` ONLY reads the head packet and marks it `in_flight` with a unique `msg_id`.
 *   - Sending bytes over UART to a transparent 4G DTU (`E840-TTL`) MUST NEVER delete the cached record!
 *   - Deletion ONLY occurs inside `gw_spooler_commit_cloud_ack()` when a valid Cloud Application-Layer ACK
 *     (`status == "ok"` AND exact matching `acked_msg_id`) is verified!
 */

#ifndef XF_GW_FLASH_SPOOLER_H
#define XF_GW_FLASH_SPOOLER_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include "../protocol/lora_frame_protocol.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GW_URGENT_QUEUE_CAP         32U
#define GW_HISTORY_QUEUE_CAP        512U
#define GW_CLOUD_ACK_TIMEOUT_MS     8000U   /* Retransmit same msg_id if no Cloud ACK within 8 seconds */

typedef struct {
    uint32_t               msg_id;          /* Strictly monotonic unique ID (>= 1) for Cloud ACK matching */
    uint32_t               collect_epoch_s;
    xf_lora_uplink_frame_t raw_frame;
    bool                   is_urgent;
    uint8_t                tx_attempts;
} gw_spool_record_t;

typedef struct {
    gw_spool_record_t urgent_ring[GW_URGENT_QUEUE_CAP];
    uint16_t          u_head;
    uint16_t          u_tail;
    uint16_t          u_count;

    gw_spool_record_t hist_ring[GW_HISTORY_QUEUE_CAP];
    uint16_t          h_head;
    uint16_t          h_tail;
    uint16_t          h_count;

    uint32_t          next_msg_id;
    uint32_t          inflight_msg_id;      /* 0 if idle; >0 while waiting for Cloud App-Layer ACK */
    bool              inflight_is_urgent;
    uint32_t          inflight_sent_ms;

    uint32_t          total_pushed;
    uint32_t          total_acked;
    uint32_t          unacked_retransmits;  /* Counts silent 4G/DTU drops caught by missing Cloud ACK! */
} gw_spooler_t;

void gw_spooler_init(gw_spooler_t *sp);

uint32_t gw_spooler_enqueue(gw_spooler_t *sp,
                            uint32_t collect_epoch_s,
                            const xf_lora_uplink_frame_t *frame,
                            bool is_urgent);

/**
 * @brief Fetch next packet to transmit (`Urgent` strictly preempts `History`).
 *        If a packet is already `inflight` and `now_ms - inflight_sent_ms < GW_CLOUD_ACK_TIMEOUT_MS`,
 *        returns false (waiting for ACK); if timed out, re-emits the SAME `msg_id` without losing data!
 */
bool gw_spooler_checkout_for_tx(gw_spooler_t *sp, uint32_t now_ms, gw_spool_record_t *out_rec);

/**
 * @brief Non-mutating read of head record (for inspection/tests)
 */
bool gw_spooler_peek_next(const gw_spooler_t *sp, gw_spool_record_t *out_rec);

/**
 * @brief ONLY way to delete a record from spooler: requires verified Cloud App-Layer ACK matching `msg_id`!
 * @return true if head record matched `ack->acked_msg_id` with `ack->status_ok` and was safely popped.
 */
bool gw_spooler_commit_cloud_ack(gw_spooler_t *sp, const xf_cloud_ack_t *ack);

/**
 * @brief Serialize spooled record (with `msg_id` & `ack_req:true` + V1.1 fields) into KuangAn-59 JSON
 */
size_t gw_format_ka59_json(const char *mine_code,
                           const char *slope_partition,
                           const gw_spool_record_t *rec,
                           uint32_t now_epoch_s,
                           char *json_out,
                           size_t json_out_cap);

#ifdef __cplusplus
}
#endif

#endif /* XF_GW_FLASH_SPOOLER_H */
