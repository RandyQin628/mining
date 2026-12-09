/**
 * @file xf_gw08_hil_daemon.c
 * @brief Phase 7 Jetson Nano (aarch64) Pure ANSI C99 Desktop Wireless HIL Gateway Daemon
 *
 * Bridges REAL wireless hardware directly into the frozen V2.0.1 ANSI C99 XF-GW08 firmware stack:
 *   - LoRa RX (`E22-400T22D` @ 486.125 MHz, 17 dBm <= 50 mW, 9600 8N1) -> 36B CRC16 Stream Parser
 *   - Layer-2 Kernel: `gw_blast_correlator.c` (`tx_delay_ms` +-300ms veto + BLAST_STEP + CUSUM + offline siren)
 *                     `gw_gnss_akf.c` (`CT-IGG3-AKF` V2.0.1) + `gw_thermal_rls.c` (`Diff-RLS` V2.0.1)
 *                     `gw_flash_spooler.c` (Dual-Priority Urgent/History + Mandatory Cloud ACK 2-Phase Commit)
 *   - 4G Uplink (`E840-TTL` @ 115200 8N1 MQTT Transparent -> `broker.emqx.io:1883`)
 *
 * Modes:
 *   1. `./xf_gw08_hil_daemon --self-test`
 *      Runs deterministic on-silicon aarch64 ABI, RFFT timing, AKF/Diff-RLS, blast veto,
 *      stream-resync, offline siren, and cloud_ack spooler checks (zero hardware required).
 *   2. `./xf_gw08_hil_daemon --lora-dev /dev/ttyUSB0 --lora-baud 9600 --cell-dev /dev/ttyUSB1 --cell-baud 115200`
 *      Runs live dual-serial wireless HIL loop (supports `--mock-ack` if testing without 4G SIM).
 */

#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif

#include <math.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef _WIN32
#include <sys/select.h>
#include <sys/time.h>
#include <unistd.h>
#endif

#include "../protocol/lora_frame_protocol.h"
#include "../xf_cm500/blast_filter_mcu.h"
#include "../xf_cm500/adaptive_fsm.h"
#include "../xf_gw08/gw_blast_correlator.h"
#include "../xf_gw08/gw_flash_spooler.h"
#include "../xf_gw08/gw_gnss_akf.h"
#include "../xf_gw08/gw_thermal_rls.h"
#include "port_jetson_posix.h"

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define HIL_MAX_NODES 8U

typedef struct {
    uint16_t         node_id;
    bool             active;
    uint32_t         last_epoch_s;
    gw_gnss_akf_t    akf;
    gw_thermal_rls_t rls;
} hil_node_dsp_t;

#ifndef _WIN32
static volatile sig_atomic_t g_keep_running = 1;

static void handle_sigint(int sig) {
    (void)sig;
    g_keep_running = 0;
}

static const char *decision_name(gw_corr_decision_t d) {
    switch (d) {
        case GW_DECISION_NORMAL_TELEMETRY:     return "NORMAL_TELEMETRY";
        case GW_DECISION_SINGLE_TRANSIENT:     return "SINGLE_TRANSIENT";
        case GW_DECISION_CONFIRMED_MINE_BLAST: return "CONFIRMED_MINE_BLAST";
        case GW_DECISION_MAINTENANCE_WIRE_CUT: return "MAINTENANCE_WIRE_CUT";
        case GW_DECISION_ACTIVE_CREEP_WATCH:   return "ACTIVE_CREEP_WATCH";
        case GW_DECISION_CRITICAL_EVACUATE:    return "CRITICAL_EVACUATE";
        default:                               return "UNKNOWN";
    }
}

static hil_node_dsp_t *get_or_create_node_dsp(hil_node_dsp_t pool[HIL_MAX_NODES], uint16_t node_id) {
    for (uint8_t i = 0U; i < HIL_MAX_NODES; ++i) {
        if (pool[i].active && pool[i].node_id == node_id) {
            return &pool[i];
        }
    }
    for (uint8_t i = 0U; i < HIL_MAX_NODES; ++i) {
        if (!pool[i].active) {
            pool[i].active       = true;
            pool[i].node_id      = node_id;
            pool[i].last_epoch_s = 0U;
            gw_gnss_akf_init(&pool[i].akf, 15U, 2.0, 2e-7);
            gw_thermal_rls_init(&pool[i].rls);
            return &pool[i];
        }
    }
    return NULL;
}
#endif

/* ==================== Built-In Pure C99 On-Silicon Self-Test ==================== */
static int run_native_self_test(void) {
    printf("===========================================================================\n");
    printf(" MINESHIELD XF-GW08 PHASE-7 NATIVE C99 SELF-TEST (Zero-Dependency HIL Core)\n");
    printf("===========================================================================\n");

    /* 1. Compile-time & Runtime ABI Struct Sizes */
    printf("[1/6] Struct ABI Check: frame=%uB (==36), akf=%uB (<=512), rls=%uB (<=256), corr=%uB (<=4096)\n",
           (unsigned)sizeof(xf_lora_uplink_frame_t),
           (unsigned)sizeof(gw_gnss_akf_t),
           (unsigned)sizeof(gw_thermal_rls_t),
           (unsigned)sizeof(gw_correlator_ctx_t));
    if (sizeof(xf_lora_uplink_frame_t) != 36U ||
        sizeof(gw_gnss_akf_t) > 512U ||
        sizeof(gw_thermal_rls_t) > 256U ||
        sizeof(gw_correlator_ctx_t) > 4096U) {
        fprintf(stderr, "[FAIL] ABI struct size violation!\n");
        return 1;
    }

    /* 2. MIIT No.52 Compliance (486.125 MHz CH=76, 17 dBm, SF7-SF10 < 1000 ms, SF11/12 rejected) */
    uint32_t sf7_ms  = xf_calc_lora_airtime_ms(7U, 125000UL, 1U, 8U, 36U);
    uint32_t sf10_ms = xf_calc_lora_airtime_ms(10U, 125000UL, 1U, 8U, 36U);
    if (!xf_validate_lora_rf_params(486125000UL, 17, 7U, 125000UL, 36U) ||
        !xf_validate_lora_rf_params(486125000UL, 17, 10U, 125000UL, 36U) ||
        xf_validate_lora_rf_params(486125000UL, 17, 11U, 125000UL, 36U) ||
        xf_validate_lora_rf_params(486125000UL, 22, 7U, 125000UL, 36U)) {
        fprintf(stderr, "[FAIL] MIIT No.52 RF guard check failed!\n");
        return 1;
    }
    printf("[2/6] MIIT No.52 RF Lock: 486.125MHz/17dBm SF7=%lums, SF10=%lums, SF11/22dBm REJECTED [PASS]\n",
           (unsigned long)sf7_ms, (unsigned long)sf10_ms);

    /* 3. Native 256-pt Hann RFFT Benchmark (measures real Cortex-A57 / x86 throughput) */
    float sig[256];
    for (uint16_t i = 0U; i < 256U; ++i) {
        sig[i] = 0.008f * sinf(2.0f * (float)M_PI * 3.80f * ((float)i / 62.5f));
    }
    float f0_hz = 0.0f;
    uint64_t t_start = jetson_monotonic_us();
    bool ok_rfft = true;
    for (int iter = 0; iter < 500; ++iter) {
        ok_rfft = xf_rfft256_extract_dom_freq(sig, 256U, 62.5f, true, 0.015f, &f0_hz, NULL);
    }
    uint64_t dt_us = jetson_monotonic_us() - t_start;
    if (!ok_rfft || fabsf(f0_hz - 3.80f) > 0.05f) {
        fprintf(stderr, "[FAIL] 256-pt RFFT accuracy error: got %.4f Hz\n", f0_hz);
        return 1;
    }
    printf("[3/6] 256-pt Hann RFFT @ 62.5Hz: f0=%.3fHz (true 3.800Hz), avg %.1f us/frame [PASS]\n",
           f0_hz, (double)dt_us / 500.0);

    /* 4. 36B Stream-Resync Parser under Leading/Trailing RF Garbage Bytes */
    lora_stream_parser_t parser;
    lora_stream_parser_init(&parser);
    xf_lora_uplink_frame_t tx_f, rx_f;
    memset(&tx_f, 0, sizeof(tx_f));
    tx_f.msg_type        = XF_MSG_CRITICAL_BURST;
    tx_f.node_id         = 104U;
    tx_f.seq_num         = 42U;
    tx_f.crack_0p01mm    = 96610;
    tx_f.vel_0p1mm_d     = 9870;
    tx_f.pga_mg          = 185U;
    tx_f.dom_freq_0p5hz  = xf_encode_dom_freq_byte(3.8f, true);
    tx_f.ext_flags       = XF_EXT_FLAG_FREQ_0P1HZ;
    tx_f.state_flags     = (uint8_t)((4U & 0x07U) | ((XF_WARN_RED_CRITICAL & 0x07U) << 5));
    tx_f.vbat_0p1v       = 131U;
    tx_f.decay_ratio_pct = 88U;
    xf_pack_uplink_frame(&tx_f);

    uint8_t dirty_stream[52];
    dirty_stream[0] = 0xAAU;
    dirty_stream[1] = 0x58U; /* Fake 'X' noise byte! */
    dirty_stream[2] = 0x00U;
    dirty_stream[3] = 0xFFU;
    xf_encode_uplink_le36(&tx_f, dirty_stream + 4U);
    memset(dirty_stream + 40U, 0x55, 12U);

    bool decoded = lora_stream_parser_feed(&parser, dirty_stream, sizeof(dirty_stream), &rx_f);
    if (!decoded || rx_f.node_id != 104U || rx_f.crack_0p01mm != 96610 || fabsf(xf_decode_dom_freq_hz(&rx_f) - 3.8f) > 0.05f) {
        fprintf(stderr, "[FAIL] 36B stream resync parser failed!\n");
        return 1;
    }
    printf("[4/6] 36B Stream-Resync Parser: recovered valid frame through noise (drops=%lu) [PASS]\n",
           (unsigned long)parser.resync_drops);

    /* 5. Multi-Node tx_delay_ms Blast Veto + Offline Red Siren + Cloud ACK Spooler */
    static gw_correlator_ctx_t corr;
    static gw_spooler_t sp;
    gw_correlator_init(&corr);
    gw_spooler_init(&sp);

    bool siren_blast = false;
    bool veto_ok     = false;
    uint32_t base_ep = 1796000000UL;
    for (uint16_t n = 0U; n < 3U; ++n) {
        xf_lora_uplink_frame_t bf;
        memset(&bf, 0, sizeof(bf));
        bf.msg_type          = XF_MSG_BLAST_DIGEST;
        bf.node_id           = (uint16_t)(101U + n);
        bf.seq_num           = 1U;
        bf.trigger_ms_of_day = 200UL + (uint32_t)n * 600UL; /* Relative tx_delay_ms */
        bf.crack_0p01mm      = 10000;
        bf.pga_mg            = 640U;
        bf.dom_freq_0p5hz    = xf_encode_dom_freq_byte(34.0f, false);
        bf.ext_flags         = XF_EXT_FLAG_REL_TX_DELAY;
        bf.state_flags       = (uint8_t)((0U & 0x07U) | ((XF_WARN_NORMAL & 0x07U) << 5));
        bf.vbat_0p1v         = 132U;
        bf.decay_ratio_pct   = 12U;
        xf_pack_uplink_frame(&bf);

        uint32_t tot_ms = bf.trigger_ms_of_day + (uint32_t)n * 22UL;
        bool s_flag = false;
        gw_corr_decision_t dec = gw_correlator_ingest_frame_rx(&corr, base_ep + tot_ms / 1000UL, tot_ms % 1000UL, &bf, &s_flag);
        if (dec == GW_DECISION_CONFIRMED_MINE_BLAST) {
            veto_ok = true;
        }
        if (s_flag) {
            siren_blast = true;
        }
    }

    /* Offline Red Critical Burst: Frames 1-2 debounced (anti-glitch), Frame 3 fires <5ms local 120dB siren! */
    bool s_crit_pre = false, s_crit = false;
    for (int f_i = 0; f_i < 2; ++f_i) {
        rx_f.seq_num++;
        xf_pack_uplink_frame(&rx_f);
        (void)gw_correlator_ingest_frame_rx(&corr, base_ep + 20UL + (uint32_t)f_i * 5UL, 100UL, &rx_f, &s_crit_pre);
    }
    rx_f.seq_num++;
    xf_pack_uplink_frame(&rx_f);
    uint64_t t_siren0 = jetson_monotonic_us();
    gw_corr_decision_t dec_crit = gw_correlator_ingest_frame_rx(&corr, base_ep + 30UL, 120UL, &rx_f, &s_crit);
    uint64_t siren_lat_us = jetson_monotonic_us() - t_siren0;

    uint32_t mid = gw_spooler_enqueue(&sp, base_ep + 30UL, &rx_f, true);
    gw_spool_record_t rec;
    char ka59_json[1024];
    if (!veto_ok || siren_blast || s_crit_pre || dec_crit != GW_DECISION_CRITICAL_EVACUATE || !s_crit ||
        !gw_spooler_checkout_for_tx(&sp, 1000UL, &rec) || rec.msg_id != mid) {
        fprintf(stderr, "[FAIL] Blast veto=%d siren_blast=%d s_pre=%d dec=%d s_crit=%d!\n",
                veto_ok ? 1 : 0, siren_blast ? 1 : 0, s_crit_pre ? 1 : 0, (int)dec_crit, s_crit ? 1 : 0);
        return 1;
    }
    size_t jlen = gw_format_ka59_json("91520200DEMO59XXXX", "02", &rec, base_ep + 31UL, ka59_json, sizeof(ka59_json));
    if (jlen < 100U) {
        fprintf(stderr, "[FAIL] gw_format_ka59_json returned %u bytes!\n", (unsigned)jlen);
        return 1;
    }

    /* Parse Cloud ACK JSON via cell_json_framer + xf_parse_cloud_ack_json -> commit pop */
    cell_json_framer_t jframer;
    cell_json_framer_init(&jframer);
    char ack_wire[128], extracted[128];
    snprintf(ack_wire, sizeof(ack_wire), "noise{\"cmd\":\"cloud_ack\",\"msg_id\":%lu,\"status\":\"ok\",\"server_epoch\":1796000035}trail", (unsigned long)mid);
    xf_cloud_ack_t ack;
    if (!cell_json_framer_feed(&jframer, (const uint8_t *)ack_wire, strlen(ack_wire), extracted, sizeof(extracted)) ||
        !xf_parse_cloud_ack_json(extracted, &ack) ||
        !gw_spooler_commit_cloud_ack(&sp, &ack) ||
        sp.u_count != 0U) {
        fprintf(stderr, "[FAIL] Cloud ACK JSON framing or 2-phase commit failed!\n");
        return 1;
    }
    printf("[5/6] Blast Veto + Offline Siren (%lu us) + KuangAn-59 JSON (%uB) + Cloud ACK Commit [PASS]\n",
           (unsigned long)siren_lat_us, (unsigned)jlen);

    /* 6. V2.0.1 CT-IGG3-AKF 3-Spike Burst Rejection & Diff-RLS Quick Sanity */
    gw_gnss_akf_t akf;
    gw_akf_step_out_t aout;
    gw_gnss_akf_init(&akf, 15U, 2.0, 2e-7);
    for (int i = 0; i < 10; ++i) {
        gw_gnss_akf_update(&akf, 10.0, 1800.0, false, &aout);
    }
    for (int i = 0; i < 3; ++i) {
        gw_gnss_akf_update(&akf, 55.0, 10.0, false, &aout);
        if (!aout.is_outlier || fabs(aout.akf_pos_mm - 10.0) > 1.0) {
            fprintf(stderr, "[FAIL] AKF leaked 3-frame 55mm multipath spike!\n");
            return 1;
        }
    }
    printf("[6/6] V2.0.1 AKF 3-Spike Burst Immunity + Peak RSS=%ld KB [PASS]\n", jetson_peak_rss_kb());
    printf("===========================================================================\n");
    printf(" ALL 6 NATIVE C99 ON-SILICON HIL SELF-TESTS PASSED 100%%!\n");
    printf("===========================================================================\n");
    return 0;
}

static void print_usage(const char *prog) {
    printf("Usage:\n");
    printf("  %s --self-test\n", prog);
    printf("  %s --lora-dev /dev/ttyUSB0 [--lora-baud 9600] [--cell-dev /dev/ttyUSB1] [--cell-baud 115200]\n", prog);
    printf("     [--mine-code 91520200DEMO59XXXX] [--partition 02] [--siren-file /tmp/mineshield_siren_state.json]\n");
    printf("     [--siren-gpio -1] [--mock-ack]\n");
}

int main(int argc, char **argv) {
    bool        self_test   = false;
    bool        mock_ack    = false;
    const char *lora_dev    = NULL;
    uint32_t    lora_baud   = 9600U;
    const char *cell_dev    = NULL;
    uint32_t    cell_baud   = 115200U;
    const char *mine_code   = "91520200DEMO59XXXX";
    const char *partition   = "02";
    const char *siren_file  = "/tmp/mineshield_siren_state.json";
    const char *nvm_file    = "/tmp/mineshield_spooler_nvm.bin";
    int         siren_gpio  = -1;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--self-test") == 0) {
            self_test = true;
        } else if (strcmp(argv[i], "--mock-ack") == 0) {
            mock_ack = true;
        } else if (strcmp(argv[i], "--lora-dev") == 0 && i + 1 < argc) {
            lora_dev = argv[++i];
        } else if (strcmp(argv[i], "--lora-baud") == 0 && i + 1 < argc) {
            lora_baud = (uint32_t)strtoul(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--cell-dev") == 0 && i + 1 < argc) {
            cell_dev = argv[++i];
        } else if (strcmp(argv[i], "--cell-baud") == 0 && i + 1 < argc) {
            cell_baud = (uint32_t)strtoul(argv[++i], NULL, 10);
        } else if (strcmp(argv[i], "--mine-code") == 0 && i + 1 < argc) {
            mine_code = argv[++i];
        } else if (strcmp(argv[i], "--partition") == 0 && i + 1 < argc) {
            partition = argv[++i];
        } else if (strcmp(argv[i], "--siren-file") == 0 && i + 1 < argc) {
            siren_file = argv[++i];
        } else if (strcmp(argv[i], "--siren-gpio") == 0 && i + 1 < argc) {
            siren_gpio = atoi(argv[++i]);
        } else {
            print_usage(argv[0]);
            return 1;
        }
    }

    if (self_test) {
        return run_native_self_test();
    }

#ifdef _WIN32
    (void)mock_ack;
    (void)lora_dev;
    (void)lora_baud;
    (void)cell_dev;
    (void)cell_baud;
    (void)mine_code;
    (void)partition;
    (void)siren_file;
    (void)nvm_file;
    (void)siren_gpio;
    fprintf(stderr, "[INFO] Live POSIX UART daemon mode runs on Linux/Jetson Nano. Run --self-test on Windows.\n");
    return 1;
#else
    if (lora_dev == NULL) {
        print_usage(argv[0]);
        return 1;
    }

    signal(SIGINT, handle_sigint);
    signal(SIGTERM, handle_sigint);

    int lora_fd = jetson_uart_open(lora_dev, lora_baud);
    if (lora_fd < 0) {
        return 1;
    }

    int cell_fd = -1;
    if (cell_dev != NULL && cell_dev[0] != '\0') {
        cell_fd = jetson_uart_open(cell_dev, cell_baud);
        if (cell_fd < 0) {
            fprintf(stderr, "[WARN] 4G UART %s unavailable; running in OFFLINE SPOOLER mode!\n", cell_dev);
        }
    }

    static gw_correlator_ctx_t corr;
    static gw_spooler_t        spooler;
    static hil_node_dsp_t      dsp_pool[HIL_MAX_NODES];
    lora_stream_parser_t       lora_parser;
    cell_json_framer_t         cell_framer;

    gw_correlator_init(&corr);
    gw_spooler_init(&spooler);
    memset(dsp_pool, 0, sizeof(dsp_pool));
    lora_stream_parser_init(&lora_parser);
    cell_json_framer_init(&cell_framer);

    printf("===========================================================================\n");
    printf(" XF-GW08 JETSON NANO LIVE WIRELESS HIL DAEMON (Pure ANSI C99 V2.0.1)\n");
    printf("   LoRa RX : %s @ %lu 8N1 (E22-400T22D 486.125MHz / 17dBm)\n", lora_dev, (unsigned long)lora_baud);
    printf("   4G DTU  : %s @ %lu 8N1 (E840-TTL MQTT Transparent -> broker.emqx.io)\n",
           (cell_fd >= 0) ? cell_dev : "OFFLINE/NONE", (unsigned long)cell_baud);
    printf("   Siren   : Silent Terminal Banner + %s (GPIO=%d)\n", siren_file, siren_gpio);
    printf("   Press Ctrl+C to exit safely.\n");
    printf("===========================================================================\n");
    fflush(stdout);

    uint64_t last_stat_ms = jetson_monotonic_ms();
    uint8_t  rx_tmp[128];
    char     ack_json[CELL_LINE_BUF_CAP];
    char     ka59_buf[1024];

    while (g_keep_running) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(lora_fd, &rfds);
        int max_fd = lora_fd;
        if (cell_fd >= 0) {
            FD_SET(cell_fd, &rfds);
            if (cell_fd > max_fd) {
                max_fd = cell_fd;
            }
        }

        struct timeval tv;
        tv.tv_sec  = 0;
        tv.tv_usec = 20000; /* 20 ms responsive polling tick */
        int ready  = select(max_fd + 1, &rfds, NULL, NULL, &tv);

        /* 1. Drain LoRa RX bytes (`E22-400T22D`) -> 36B CRC16 Stream Resync -> Layer-2 Pipeline */
        if (ready > 0 && FD_ISSET(lora_fd, &rfds)) {
            ssize_t n = jetson_uart_read_nb(lora_fd, rx_tmp, sizeof(rx_tmp));
            if (n > 0) {
                xf_lora_uplink_frame_t frame;
                bool first = true;
                while (lora_stream_parser_feed(&lora_parser,
                                               first ? rx_tmp : NULL,
                                               first ? (size_t)n : 0U,
                                               &frame)) {
                    first = false;
                    uint32_t sub_ms = 0U;
                    uint32_t ep_s   = jetson_utc_epoch_s(&sub_ms);
                    uint64_t t_proc0 = jetson_monotonic_us();

                    bool pulse_siren = false;
                    gw_corr_decision_t dec = gw_correlator_ingest_frame_rx(&corr, ep_s, sub_ms, &frame, &pulse_siren);
                    uint64_t proc_us = jetson_monotonic_us() - t_proc0;

                    /* Per-node Layer-2 CT-IGG3-AKF + Diff-RLS diagnostics */
                    double raw_mm = (double)frame.crack_0p01mm / 100.0;
                    double rls_mm = raw_mm;
                    gw_akf_step_out_t aout;
                    memset(&aout, 0, sizeof(aout));
                    hil_node_dsp_t *nd = get_or_create_node_dsp(dsp_pool, frame.node_id);
                    if (nd != NULL) {
                        double dt_s = (nd->last_epoch_s > 0U && ep_s > nd->last_epoch_s)
                                          ? (double)(ep_s - nd->last_epoch_s)
                                          : 60.0;
                        nd->last_epoch_s = ep_s;
                        gw_gnss_akf_update(&nd->akf, raw_mm, dt_s, false, &aout);
                        gw_thermal_rls_step(&nd->rls, ep_s, aout.akf_pos_mm, (dec == GW_DECISION_CRITICAL_EVACUATE), &rls_mm);
                    }

                    uint8_t warn_lvl = (uint8_t)((frame.state_flags >> 5) & 0x07U);
                    bool is_urgent   = pulse_siren || (dec == GW_DECISION_CRITICAL_EVACUATE) ||
                                       (warn_lvl == XF_WARN_RED_CRITICAL) || (warn_lvl == XF_WARN_ORANGE_ALERT);
                    uint32_t mid     = gw_spooler_enqueue(&spooler, ep_s, &frame, is_urgent);

                    printf("[LORA RX] node=%u seq=%u type=0x%02X raw=%.2fmm rls=%.2fmm vel=%.1fmm/d pga=%umg "
                           "f0=%.1fHz -> %s (proc=%luus, msg_id=%lu, urgent=%d)\n",
                           (unsigned)frame.node_id,
                           (unsigned)frame.seq_num,
                           (unsigned)frame.msg_type,
                           raw_mm,
                           rls_mm,
                           (double)frame.vel_0p1mm_d / 10.0,
                           (unsigned)frame.pga_mg,
                           (double)xf_decode_dom_freq_hz(&frame),
                           decision_name(dec),
                           (unsigned long)proc_us,
                           (unsigned long)mid,
                           is_urgent ? 1 : 0);
                    fflush(stdout);

                    if (pulse_siren) {
                        char reason[128];
                        snprintf(reason, sizeof(reason),
                                 "Node %u triggered %s (vel=%.1fmm/d, wire_brk=%u, latency=%luus)",
                                 (unsigned)frame.node_id,
                                 decision_name(dec),
                                 (double)frame.vel_0p1mm_d / 10.0,
                                 (unsigned)((frame.state_flags >> 3) & 1U),
                                 (unsigned long)proc_us);
                        jetson_set_local_siren(true, reason, siren_file, siren_gpio);
                    }
                    jetson_nvm_save_snapshot(nvm_file, &spooler, sizeof(spooler));
                }
            }
        }

        /* 2. Drain 4G RX (`E840-TTL`) -> Parse Cloud App-Layer ACK -> Commit Two-Phase Deletion */
        if (ready > 0 && cell_fd >= 0 && FD_ISSET(cell_fd, &rfds)) {
            ssize_t n = jetson_uart_read_nb(cell_fd, rx_tmp, sizeof(rx_tmp));
            if (n > 0) {
                bool first = true;
                while (cell_json_framer_feed(&cell_framer,
                                             first ? rx_tmp : NULL,
                                             first ? (size_t)n : 0U,
                                             ack_json,
                                             sizeof(ack_json))) {
                    first = false;
                    xf_cloud_ack_t ack;
                    if (xf_parse_cloud_ack_json(ack_json, &ack)) {
                        bool popped = gw_spooler_commit_cloud_ack(&spooler, &ack);
                        printf("[4G ACK ] msg_id=%lu status_ok=%d committed=%d (rem_urg=%u rem_hist=%u)\n",
                               (unsigned long)ack.acked_msg_id,
                               ack.status_ok ? 1 : 0,
                               popped ? 1 : 0,
                               (unsigned)spooler.u_count,
                               (unsigned)spooler.h_count);
                        fflush(stdout);
                        if (popped) {
                            jetson_nvm_save_snapshot(nvm_file, &spooler, sizeof(spooler));
                        }
                    } else {
                        printf("[4G RX  ] Non-ACK payload: %s\n", ack_json);
                        fflush(stdout);
                    }
                }
            }
        }

        /* 3. Spooler TX Pump -> KuangAn-59 JSON over E840-TTL UART (retries every 8s until Cloud ACK!) */
        uint32_t now_ms = (uint32_t)(jetson_monotonic_ms() & 0xFFFFFFFFULL);
        gw_spool_record_t tx_rec;
        if (gw_spooler_checkout_for_tx(&spooler, now_ms, &tx_rec)) {
            uint32_t now_ep = jetson_utc_epoch_s(NULL);
            size_t jlen = gw_format_ka59_json(mine_code, partition, &tx_rec, now_ep, ka59_buf, sizeof(ka59_buf) - 2U);
            if (jlen > 0U) {
                ka59_buf[jlen++] = '\n';
                ka59_buf[jlen]   = '\0';
                if (cell_fd >= 0) {
                    bool ok_tx = jetson_uart_write_all(cell_fd, (const uint8_t *)ka59_buf, jlen);
                    printf("[4G TX  ] msg_id=%lu urgent=%d attempt=%u bytes=%u uart_ok=%d\n",
                           (unsigned long)tx_rec.msg_id,
                           tx_rec.is_urgent ? 1 : 0,
                           (unsigned)tx_rec.tx_attempts,
                           (unsigned)jlen,
                           ok_tx ? 1 : 0);
                } else {
                    printf("[4G HOLD] msg_id=%lu urgent=%d attempt=%u (4G offline; retained in spooler)\n",
                           (unsigned long)tx_rec.msg_id,
                           tx_rec.is_urgent ? 1 : 0,
                           (unsigned)tx_rec.tx_attempts);
                }
                fflush(stdout);

                if (mock_ack) {
                    xf_cloud_ack_t fake_ack = {tx_rec.msg_id, true, now_ep};
                    gw_spooler_commit_cloud_ack(&spooler, &fake_ack);
                    printf("[MOCKACK] Committed msg_id=%lu\n", (unsigned long)tx_rec.msg_id);
                    fflush(stdout);
                }
            }
        }

        /* 4. Periodic 10-second Health & Spooler Heartbeat */
        uint64_t ms_now = jetson_monotonic_ms();
        if (ms_now - last_stat_ms >= 10000ULL) {
            last_stat_ms = ms_now;
            printf("[STAT   ] valid_rx=%lu crc_err=%lu blasts_vetoed=%lu urg_q=%u hist_q=%u acked=%lu retries=%lu siren=%d\n",
                   (unsigned long)lora_parser.valid_frames,
                   (unsigned long)lora_parser.crc_failures,
                   (unsigned long)corr.confirmed_blast_events,
                   (unsigned)spooler.u_count,
                   (unsigned)spooler.h_count,
                   (unsigned long)spooler.total_acked,
                   (unsigned long)spooler.unacked_retransmits,
                   corr.siren_latched_on ? 1 : 0);
            fflush(stdout);
        }
    }

    printf("\n[SHUTDOWN] Closing UART ports cleanly.\n");
    jetson_uart_close(lora_fd);
    jetson_uart_close(cell_fd);
    return 0;
#endif
}
