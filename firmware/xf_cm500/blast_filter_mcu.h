/**
 * @file blast_filter_mcu.h
 * @brief V2.0 Edge 4s Wakeup Window 6-D White-Box Classifier, 256-pt Hann RFFT & Recursive STA/LTA
 *
 * Runs locally on STM32L431RCT6 (Cortex-M4F, zero dynamic memory allocation, < 4 KB total SRAM)
 * immediately after LIS2DW12 Wake-on-Motion / SW1 Wire-Break interrupt or quiet f0 heartbeat.
 */

#ifndef XF_BLAST_FILTER_MCU_H
#define XF_BLAST_FILTER_MCU_H

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

#define XF_MEMS_SAMPLE_RATE_HZ      200U    /* Legacy default dynamic burst rate (Hz) */
#define XF_ADXL355_ODR_QUIET_HZ     62.5f   /* ADXL355 FILTER 0x28=0b0110: LPF 15.625 Hz, 256-pt = 4.096 s */
#define XF_ADXL355_ODR_EVENT_HZ     250.0f  /* ADXL355 FILTER 0x28=0b0100: LPF 62.5 Hz, 256-pt = 1.024 s */
#define XF_RFFT_N                   256U    /* Fixed 256-point Radix-2 real FFT size */
#define XF_QUIET_GATE_RMS_DEF_G     0.015f  /* Brienz 2025 quiet-gating default RMS ceiling (gn) */
#define XF_QUIET_GATE_KURT_MAX      5.0f    /* Brienz 2025 quiet-gating max excess kurtosis */

#define XF_CRACK_SAMPLE_RATE_HZ     10U     /* 10 Hz synchronous encoder sampling */
#define XF_JUDGE_WIN_SEC            4U      /* 4.0-second edge discrimination window */
#define XF_MEMS_WIN_SAMPLES         (XF_MEMS_SAMPLE_RATE_HZ * XF_JUDGE_WIN_SEC)   /* 800 samples */
#define XF_CRACK_WIN_SAMPLES        (XF_CRACK_SAMPLE_RATE_HZ * XF_JUDGE_WIN_SEC)  /* 40 samples */

typedef enum {
    EVT_QUIET_NOISE          = 0, /* Ambient micro-tremor, return to sleep */
    EVT_BLAST_IMPULSE        = 1, /* High-freq (>12Hz) rapid-decay blast shock with elastic rebound */
    EVT_BLAST_INDUCED_SLIP   = 2, /* Blast shock triggered irreversible crack step/creep -> ESCALATE! */
    EVT_REAL_SHEAR_CREEP     = 3, /* Low-freq sustained rock/soil deformation or micro-seismic swarm */
    EVT_WIRE_BREAK_CRITICAL  = 4, /* Wire snapped + concurrent host tilt/shock -> RED IMPENDING FAILURE! */
    EVT_WIRE_BREAK_EXTERNAL  = 5, /* Wire snapped cleanly with static host posture -> Maintenance alert */
    EVT_HAUL_TRUCK_NOISE     = 6  /* Continuous 0.3-7.5 Hz low-kurtosis flat-decay truck rumble -> suppress */
} xf_edge_event_class_t;

typedef struct {
    /* Raw synchronous window inputs (ABI-locked V1.1/V2.0 layout) */
    const float *accel_mag_dyn_g;       /* Gravity-removed dynamic acceleration norm (gn) */
    uint16_t     accel_len;
    const float *crack_series_mm;       /* Crack reading sequence (mm) during 4s window @ 10 Hz */
    uint16_t     crack_len;
    float        pre_wake_crack_mm;     /* Baseline crack width before wakeup interrupt (mm) */
    float        pre_wake_tilt_deg;     /* Baseline resultant tilt before wakeup (deg) */
    float        post_wake_tilt_deg;    /* Resultant tilt at end of window (deg) */
    bool         wire_break_sw_active;  /* True if SW1 tension-loss micro-switch triggered */
} xf_judge_window_input_t;

typedef struct {
    /* V1.1 binary-compatible prefix (fields 0..6 unchanged) */
    xf_edge_event_class_t event_class;
    uint16_t pga_mg;                    /* Peak dynamic acceleration in mg */
    float    hf_energy_ratio;           /* E(>12Hz) / E(total) in [0.0, 1.0] */
    float    tail_decay_ratio;          /* RMS(last 1.5s) / RMS(peak 0.5s) */
    float    dom_freq_hz;               /* Dominant frequency (Hz) via 256-pt Hann RFFT + 3-pt interp */
    float    residual_crack_mm;         /* Irreversible crack change L_end - L_pre (mm) */
    float    tail_crack_rate_mm_s;      /* Ongoing crack opening rate in final 2s (mm/s) */
    /* V2.0 appended 6-D white-box diagnostics */
    float    excess_kurtosis;           /* 4th central moment / sigma^4 - 3.0 */
    float    rise_time_s;               /* Time from window start to PGA peak (s) */
    uint16_t natural_ms_impulses;       /* Impulsive natural rock micro-fracture count in window */
} xf_judge_window_result_t;

/* ==================== O(1) Recursive STA/LTA Trigger & Relative tx_delay_ms ==================== */
typedef struct {
    float    sta_energy;
    float    lta_energy;
    float    alpha_sta;
    float    alpha_lta;
    float    trigger_ratio;
    float    detox_ratio;
    bool     initialized;
    bool     in_event;
    uint16_t warmup_left;
    uint32_t trigger_tick_ms;
    uint16_t event_count;
} xf_stalta_ctx_t;

void     xf_stalta_init(xf_stalta_ctx_t *ctx, float fs_hz, float trigger_ratio);
bool     xf_stalta_step(xf_stalta_ctx_t *ctx, float accel_dyn_g, uint32_t now_tick_ms);
uint32_t xf_stalta_compute_tx_delay_ms(const xf_stalta_ctx_t *ctx, uint32_t tx_ready_tick_ms);

/* ==================== Dual-Rate 256-pt Hann RFFT + 3-pt Log-Parabolic Interp ==================== */
/**
 * @brief Extract sub-0.1Hz dominant frequency using periodic 256-pt Hann RFFT + 3-pt log-parabolic interp.
 * @param samples           Time-domain dynamic acceleration samples (gn), len >= 256
 * @param len               Sample count (>= 256; if > 256 selects peak-energy 256-pt sub-window)
 * @param fs_hz             True hardware MEMS sampling rate (e.g. ADXL355 62.5 Hz quiet / 250 Hz event)
 * @param enable_quiet_gate True for Brienz 2025 ambient f0 gating (rejects noisy/impulsive windows -> false)
 * @param quiet_rms_th_g    Quiet-gate RMS threshold in gn (<=0 uses default 0.015 g)
 * @param out_dom_hz        Output interpolated dominant frequency (0.0f if rejected/invalid)
 * @param out_kurtosis      Optional output excess kurtosis (may be NULL)
 * @return true if valid frequency extracted, false if invalid or rejected by quiet gate
 */
bool xf_rfft256_extract_dom_freq(const float *samples,
                                 uint16_t len,
                                 float fs_hz,
                                 bool enable_quiet_gate,
                                 float quiet_rms_th_g,
                                 float *out_dom_hz,
                                 float *out_kurtosis);

/**
 * @brief Parameterized 6-D white-box 4-branch wakeup window classifier (supports 200/250 Hz etc.)
 */
void xf_classify_wakeup_window_ex(const xf_judge_window_input_t *in,
                                  float accel_fs_hz,
                                  xf_judge_window_result_t *out);

/**
 * @brief Classify a 4-second wakeup window (default 200 Hz ABI wrapper around xf_classify_wakeup_window_ex)
 */
void xf_classify_wakeup_window(const xf_judge_window_input_t *in, xf_judge_window_result_t *out);

#ifdef __cplusplus
}
#endif

#endif /* XF_BLAST_FILTER_MCU_H */
