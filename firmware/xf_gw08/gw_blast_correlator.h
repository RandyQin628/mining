/**
 * @file gw_blast_correlator.h
 * @brief Layer-2 Gateway Multi-Node Blast Sync Veto, BLAST_STEP Offset Stripper & Offline Siren Breaker
 *
 * Pure ANSI C99, zero dynamic memory allocation (`malloc`-free), silicon-agnostic.
 */

#ifndef XF_GW_BLAST_CORRELATOR_H
#define XF_GW_BLAST_CORRELATOR_H

#include <stdint.h>
#include <stdbool.h>
#include "../protocol/lora_frame_protocol.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GW_MAX_TRACKED_NODES            32U
#define GW_BLAST_RING_CAP               16U
#define GW_BLAST_SYNC_WINDOW_MS         250U    /* Multi-node seismic P/S wave arrival window (+-250 ms) */
#define GW_MAX_BLAST_SCHED_WINDOWS      4U      /* Up to 4 daily scheduled blasting windows from SaaS */
#define GW_BLAST_STEP_MAX_0P01MM        500     /* Max permanent loosening step attributed to blast: 5.00 mm */
#define GW_BLAST_STEP_MIN_0P01MM        50      /* Min step worth compensating: 0.50 mm */
#define GW_PRE_SNAP_VEL_TH_0P1MM_D      100     /* >= 10.0 mm/d prior velocity proves genuine collapse wire-snap */

typedef enum {
    GW_DECISION_NORMAL_TELEMETRY     = 0, /* Routine S0 heartbeat -> archive & batch upload */
    GW_DECISION_SINGLE_TRANSIENT     = 1, /* Isolated single-node bump -> log notice, no alarm */
    GW_DECISION_CONFIRMED_MINE_BLAST = 2, /* >=2 nodes shocked in sync (or scheduled blast) -> VETO ALARM! */
    GW_DECISION_MAINTENANCE_WIRE_CUT = 3, /* Wire cut WITHOUT pre-snap creep/velocity -> ops ticket, NO siren! */
    GW_DECISION_ACTIVE_CREEP_WATCH   = 4, /* S2/S3 creep -> wake GNSS & push creep packet */
    GW_DECISION_CRITICAL_EVACUATE    = 5  /* Non-blast Red/Orange or Collapse Wire-Snap -> LOCAL SIREN (<10ms)! */
} gw_corr_decision_t;

typedef struct {
    uint16_t start_min_of_day;          /* e.g. 12*60 = 720 (12:00) */
    uint16_t end_min_of_day;            /* e.g. 12*60+30 = 750 (12:30) */
    bool     enabled;
} gw_blast_window_cfg_t;

typedef struct {
    uint16_t node_id;
    bool     active;
    int32_t  last_raw_crack_0p01mm;
    int32_t  pre_blast_crack_0p01mm;
    int32_t  accum_blast_step_0p01mm;   /* Cumulative permanent `BLAST_STEP` offset subtracted from vel */
    int32_t  last_valid_vel_0p1mm_d;    /* Prior deformation velocity for wire-snap provenance check */
    uint32_t last_sample_epoch_s;
    bool     awaiting_blast_settle;     /* Waiting post-blast observation frame to lock `BLAST_STEP` */
} gw_node_state_t;

typedef struct {
    uint16_t node_id;
    uint32_t trigger_ms_of_day;
    uint16_t pga_mg;
    uint8_t  msg_type;
    uint8_t  warn_level;
    bool     valid;
} gw_shock_slot_t;

typedef struct {
    gw_shock_slot_t       ring[GW_BLAST_RING_CAP];
    uint8_t               write_idx;
    gw_node_state_t       nodes[GW_MAX_TRACKED_NODES];
    gw_blast_window_cfg_t sched_windows[GW_MAX_BLAST_SCHED_WINDOWS];
    uint32_t              confirmed_blast_events;
    uint32_t              compensated_step_events;
    uint8_t               highest_node_fsm;
    bool                  siren_latched_on;
    uint8_t               gnss_efuse_mask;
} gw_correlator_ctx_t;

void gw_correlator_init(gw_correlator_ctx_t *ctx);

/**
 * @brief Configure a daily scheduled mine blasting window (pushed from Cloud C3)
 */
bool gw_correlator_set_blast_window(gw_correlator_ctx_t *ctx,
                                    uint8_t slot_idx,
                                    uint16_t start_min,
                                    uint16_t end_min,
                                    bool enabled);

/**
 * @brief Ingest a verified 36-byte V1.1 uplink frame, apply multi-node blast veto,
 *        strip permanent `BLAST_STEP` loosening offset from differential velocity,
 *        and evaluate offline local siren circuit-breaker.
 * @param ctx               Correlator context
 * @param epoch_s           Current gateway TCXO RTC epoch seconds
 * @param frame_inout       Verified 36B frame (its `vel_0p1mm_d` & `ext_flags` are updated if `BLAST_STEP` stripped!)
 * @param out_pulse_siren   Set true if gateway must immediately fire local 120dB siren
 * @return Correlation decision enum
 */
gw_corr_decision_t gw_correlator_ingest_frame(gw_correlator_ctx_t *ctx,
                                              uint32_t epoch_s,
                                              xf_lora_uplink_frame_t *frame_inout,
                                              bool *out_pulse_siren);

uint8_t gw_schedule_gnss_efuse(gw_correlator_ctx_t *ctx,
                               uint32_t utc_epoch_s,
                               float rain_1h_mm,
                               uint8_t configured_gnss_ports_mask);

/** Lookup cumulative `BLAST_STEP` offset (in 0.01 mm) recorded for a given node */
int32_t gw_correlator_get_node_blast_step_0p01mm(const gw_correlator_ctx_t *ctx, uint16_t node_id);

#ifdef __cplusplus
}
#endif

#endif /* XF_GW_BLAST_CORRELATOR_H */
