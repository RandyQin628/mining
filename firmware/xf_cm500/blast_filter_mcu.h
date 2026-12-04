/**
 * @file blast_filter_mcu.h
 * @brief Edge 3-5s Wakeup Window Blast/Truck Vibration Rejection & Wire-Break Classifier
 *
 * Runs locally on STM32L431RCT6 (Cortex-M4F, zero dynamic memory allocation, < 4 KB SRAM)
 * immediately after LIS2DW12 Wake-on-Motion or SW1 Wire-Break hardware interrupt.
 */

#ifndef XF_BLAST_FILTER_MCU_H
#define XF_BLAST_FILTER_MCU_H

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

#define XF_MEMS_SAMPLE_RATE_HZ      200U    /* 200 Hz ADXL355 dynamic burst rate */
#define XF_CRACK_SAMPLE_RATE_HZ     10U     /* 10 Hz synchronous encoder sampling */
#define XF_JUDGE_WIN_SEC            4U      /* 4.0-second edge discrimination window */
#define XF_MEMS_WIN_SAMPLES         (XF_MEMS_SAMPLE_RATE_HZ * XF_JUDGE_WIN_SEC)   /* 800 samples */
#define XF_CRACK_WIN_SAMPLES        (XF_CRACK_SAMPLE_RATE_HZ * XF_JUDGE_WIN_SEC)  /* 40 samples */

typedef enum {
    EVT_QUIET_NOISE          = 0, /* Ambient micro-tremor, return to sleep */
    EVT_BLAST_IMPULSE        = 1, /* High-freq (>10Hz) rapid-decay blast/truck shock with elastic rebound */
    EVT_BLAST_INDUCED_SLIP   = 2, /* Blast shock triggered irreversible crack step/creep -> ESCALATE! */
    EVT_REAL_SHEAR_CREEP     = 3, /* Low-freq sustained rock/soil deformation or micro-seismic swarm */
    EVT_WIRE_BREAK_CRITICAL  = 4, /* Wire snapped + concurrent host tilt/shock -> RED IMPENDING FAILURE! */
    EVT_WIRE_BREAK_EXTERNAL  = 5  /* Wire snapped cleanly with static host posture -> Maintenance alert */
} xf_edge_event_class_t;

typedef struct {
    /* Raw synchronous window inputs */
    const float *accel_mag_dyn_g;       /* [800] Gravity-removed dynamic acceleration norm (gn) @ 200 Hz */
    uint16_t     accel_len;
    const float *crack_series_mm;       /* [40]  Crack reading sequence (mm) during 4s window @ 10 Hz */
    uint16_t     crack_len;
    float        pre_wake_crack_mm;     /* Baseline crack width before wakeup interrupt (mm) */
    float        pre_wake_tilt_deg;     /* Baseline resultant tilt before wakeup (deg) */
    float        post_wake_tilt_deg;    /* Resultant tilt at end of window (deg) */
    bool         wire_break_sw_active;  /* True if SW1 tension-loss micro-switch triggered */
} xf_judge_window_input_t;

typedef struct {
    xf_edge_event_class_t event_class;
    uint16_t pga_mg;                    /* Peak dynamic acceleration in mg */
    float    hf_energy_ratio;           /* E(>10Hz) / E(total) in [0.0, 1.0] */
    float    tail_decay_ratio;          /* RMS(last 1.5s) / RMS(peak 0.5s) */
    float    dom_freq_hz;               /* Estimated dominant frequency (Hz) via zero-crossing */
    float    residual_crack_mm;         /* Irreversible crack change L_end - L_pre (mm) */
    float    tail_crack_rate_mm_s;      /* Ongoing crack opening rate in final 2s (mm/s) */
} xf_judge_window_result_t;

/**
 * @brief Classify a 4-second wakeup window into blast disturbance vs real slope hazard
 */
void xf_classify_wakeup_window(const xf_judge_window_input_t *in, xf_judge_window_result_t *out);

#ifdef __cplusplus
}
#endif

#endif /* XF_BLAST_FILTER_MCU_H */
