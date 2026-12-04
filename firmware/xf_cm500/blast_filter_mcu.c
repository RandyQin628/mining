/**
 * @file blast_filter_mcu.c
 * @brief Deterministic C99 implementation of 2nd-order Butterworth 10Hz HPF & Blast Classifier
 */

#include "blast_filter_mcu.h"
#include <math.h>
#include <stddef.h>

/*
 * 2nd-order Butterworth High-Pass Filter @ fc = 10.0 Hz, fs = 200.0 Hz
 * Pre-warped digital biquad coefficients: K = tan(pi * 10 / 200) = 0.15838444
 *   b0 =  0.8005924f,  b1 = -1.6011848f,  b2 = 0.8005924f
 *   a1 = -1.5610181f,  a2 =  0.6413515f
 */
static float biquad_hpf_10hz_step(float x, float *z1, float *z2) {
    const float b0 =  0.8005924f;
    const float b1 = -1.6011848f;
    const float b2 =  0.8005924f;
    const float a1 = -1.5610181f;
    const float a2 =  0.6413515f;

    float y = b0 * x + (*z1);
    *z1 = b1 * x - a1 * y + (*z2);
    *z2 = b2 * x - a2 * y;
    return y;
}

void xf_classify_wakeup_window(const xf_judge_window_input_t *in, xf_judge_window_result_t *out) {
    if (in == NULL || out == NULL) {
        return;
    }

    out->event_class          = EVT_QUIET_NOISE;
    out->pga_mg               = 0U;
    out->hf_energy_ratio      = 0.0f;
    out->tail_decay_ratio     = 1.0f;
    out->dom_freq_hz          = 0.0f;
    out->residual_crack_mm    = 0.0f;
    out->tail_crack_rate_mm_s = 0.0f;

    /* 1. Compute dynamic acceleration time-frequency metrics */
    float z1 = 0.0f, z2 = 0.0f;
    float total_energy = 1e-9f;
    float hf_energy    = 0.0f;
    float peak_g       = 0.0f;

    /* Partition 800 samples (4s) into 8 sub-blocks of 100 samples (0.5s each) for decay envelope */
    float block_sq_sum[8] = {0.0f};
    uint16_t zero_crossings = 0U;
    float prev_centered = 0.0f;

    /* Compute mean first to center positive-only norm or DC offset for zero-crossing frequency */
    float mean_acc = 0.0f;
    for (uint16_t i = 0; i < in->accel_len; ++i) {
        mean_acc += in->accel_mag_dyn_g[i];
    }
    if (in->accel_len > 0U) {
        mean_acc /= (float)in->accel_len;
    }

    for (uint16_t i = 0; i < in->accel_len; ++i) {
        float a = in->accel_mag_dyn_g[i];
        float abs_a = fabsf(a);
        if (abs_a > peak_g) {
            peak_g = abs_a;
        }

        float centered = a - mean_acc;
        float hp = biquad_hpf_10hz_step(centered, &z1, &z2);

        total_energy += centered * centered;
        hf_energy    += hp * hp;

        uint16_t blk = (uint16_t)((i * 8U) / (in->accel_len > 0U ? in->accel_len : 1U));
        if (blk < 8U) {
            block_sq_sum[blk] += centered * centered;
        }

        if (i > 0U && ((centered >= 0.0f && prev_centered < 0.0f) || (centered < 0.0f && prev_centered >= 0.0f))) {
            ++zero_crossings;
        }
        prev_centered = centered;
    }

    float pga_mg_f = peak_g * 1000.0f;
    out->pga_mg = (pga_mg_f > 65535.0f) ? 65535U : (uint16_t)(pga_mg_f + 0.5f);
    out->hf_energy_ratio = hf_energy / total_energy;

    if (in->accel_len > 1U) {
        float duration_s = (float)in->accel_len / (float)XF_MEMS_SAMPLE_RATE_HZ;
        out->dom_freq_hz = ((float)zero_crossings / 2.0f) / duration_s;
    }

    float max_blk_rms = 1e-6f;
    for (uint8_t b = 0; b < 5U; ++b) {
        float rms = sqrtf(block_sq_sum[b] / 100.0f);
        if (rms > max_blk_rms) {
            max_blk_rms = rms;
        }
    }
    /* Average RMS of the final 1.5 seconds (blocks 5, 6, 7) */
    float tail_rms = sqrtf((block_sq_sum[5] + block_sq_sum[6] + block_sq_sum[7]) / 300.0f);
    out->tail_decay_ratio = tail_rms / max_blk_rms;

    /* 2. Compute crack residual displacement and ongoing tail rate */
    if (in->crack_len >= 4U && in->crack_series_mm != NULL) {
        /* Average last 3 samples (0.3s) to suppress quantization jitter */
        uint16_t n = in->crack_len;
        float l_end = (in->crack_series_mm[n - 1U] + in->crack_series_mm[n - 2U] + in->crack_series_mm[n - 3U]) / 3.0f;
        float l_mid = in->crack_series_mm[n / 2U];
        float dt_tail = (float)(n - 1U - (n / 2U)) / (float)XF_CRACK_SAMPLE_RATE_HZ;

        out->residual_crack_mm = l_end - in->pre_wake_crack_mm;
        if (dt_tail > 0.05f) {
            out->tail_crack_rate_mm_s = (l_end - l_mid) / dt_tail;
        }
    }

    float tilt_delta_deg = fabsf(in->post_wake_tilt_deg - in->pre_wake_tilt_deg);

    /* 3. Priority #1: Wire-Break Physical Cause Discrimination (Patent Core) */
    if (in->wire_break_sw_active) {
        /* Check pre-snap rapid pulling in the first half of the window before tension snap */
        float max_pre_snap_jump = 0.0f;
        for (uint16_t k = 0; k < in->crack_len; ++k) {
            float d = in->crack_series_mm[k] - in->pre_wake_crack_mm;
            if (d > max_pre_snap_jump) {
                max_pre_snap_jump = d;
            }
        }
        if (tilt_delta_deg >= 0.40f || max_pre_snap_jump >= 8.0f ||
            (out->pga_mg >= 150U && out->tail_decay_ratio > 0.35f)) {
            out->event_class = EVT_WIRE_BREAK_CRITICAL;
        } else {
            out->event_class = EVT_WIRE_BREAK_EXTERNAL;
        }
        return;
    }

    /* 4. Priority #2: Distinguish Mine Blast Impulse vs Blast-Induced Slip vs Real Creep */
    bool is_high_freq_transient = (out->pga_mg >= 15U) &&
                                  (out->hf_energy_ratio >= 0.55f || out->dom_freq_hz >= 10.0f) &&
                                  (out->tail_decay_ratio <= 0.35f);

    if (is_high_freq_transient) {
        /* Crucial safety check: Did the blast trigger an irreversible crack opening step? */
        if (fabsf(out->residual_crack_mm) >= 2.0f || out->tail_crack_rate_mm_s >= 0.15f || tilt_delta_deg >= 0.30f) {
            out->event_class = EVT_BLAST_INDUCED_SLIP;
        } else {
            out->event_class = EVT_BLAST_IMPULSE;
        }
        return;
    }

    /* 5. Priority #3: Low-frequency genuine deformation or micro-fracture swarm */
    if (fabsf(out->residual_crack_mm) >= 0.5f || fabsf(out->tail_crack_rate_mm_s) >= 0.05f ||
        tilt_delta_deg >= 0.15f || out->pga_mg >= 20U) {
        out->event_class = EVT_REAL_SHEAR_CREEP;
    } else {
        out->event_class = EVT_QUIET_NOISE;
    }
}
