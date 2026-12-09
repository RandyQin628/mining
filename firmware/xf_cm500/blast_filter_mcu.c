/**
 * @file blast_filter_mcu.c
 * @brief V2.0 Pure C99 256-pt Hann RFFT + 3-pt Log-Parabolic Interp, O(1) STA/LTA & 6-D Classifier
 *
 * Memory Discipline (STM32L431 64 KB SRAM):
 *   - Zero heap allocation (`malloc`-free)
 *   - Hann window & FFT stage twiddles stored in Flash `.rodata` (0 B SRAM)
 *   - Peak temporary stack workspace in `xf_rfft256_extract_dom_freq`: 2,048 B (`float re[256], im[256]`)
 */

#include "blast_filter_mcu.h"
#include "../protocol/lora_frame_protocol.h"
#include <math.h>
#include <stddef.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* 256-point periodic (DFT-even) Hann window in Flash ROM (1,024 Bytes `.rodata`, 0 Bytes SRAM) */
static const float k_hann256[XF_RFFT_N] = {
    0.0000000f, 0.0001506f, 0.0006023f, 0.0013548f, 0.0024076f, 0.0037602f, 0.0054117f, 0.0073612f,
    0.0096074f, 0.0121489f, 0.0149844f, 0.0181120f, 0.0215298f, 0.0252359f, 0.0292280f, 0.0335036f,
    0.0380602f, 0.0428951f, 0.0480054f, 0.0533878f, 0.0590394f, 0.0649565f, 0.0711357f, 0.0775732f,
    0.0842652f, 0.0912076f, 0.0983962f, 0.1058268f, 0.1134948f, 0.1213956f, 0.1295244f, 0.1378765f,
    0.1464466f, 0.1552297f, 0.1642205f, 0.1734136f, 0.1828034f, 0.1923842f, 0.2021503f, 0.2120959f,
    0.2222149f, 0.2325012f, 0.2429486f, 0.2535509f, 0.2643016f, 0.2751943f, 0.2862225f, 0.2973793f,
    0.3086583f, 0.3200525f, 0.3315551f, 0.3431591f, 0.3548577f, 0.3666436f, 0.3785099f, 0.3904494f,
    0.4024548f, 0.4145191f, 0.4266348f, 0.4387947f, 0.4509914f, 0.4632177f, 0.4754662f, 0.4877294f,
    0.5000000f, 0.5122706f, 0.5245338f, 0.5367823f, 0.5490086f, 0.5612053f, 0.5733652f, 0.5854809f,
    0.5975452f, 0.6095506f, 0.6214901f, 0.6333564f, 0.6451423f, 0.6568409f, 0.6684449f, 0.6799475f,
    0.6913417f, 0.7026207f, 0.7137775f, 0.7248057f, 0.7356984f, 0.7464491f, 0.7570514f, 0.7674988f,
    0.7777851f, 0.7879041f, 0.7978497f, 0.8076158f, 0.8171966f, 0.8265864f, 0.8357795f, 0.8447703f,
    0.8535534f, 0.8621235f, 0.8704756f, 0.8786044f, 0.8865052f, 0.8941732f, 0.9016038f, 0.9087924f,
    0.9157348f, 0.9224268f, 0.9288643f, 0.9350435f, 0.9409606f, 0.9466122f, 0.9519946f, 0.9571049f,
    0.9619398f, 0.9664964f, 0.9707720f, 0.9747641f, 0.9784702f, 0.9818880f, 0.9850156f, 0.9878511f,
    0.9903926f, 0.9926388f, 0.9945883f, 0.9962398f, 0.9975924f, 0.9986452f, 0.9993977f, 0.9998494f,
    1.0000000f, 0.9998494f, 0.9993977f, 0.9986452f, 0.9975924f, 0.9962398f, 0.9945883f, 0.9926388f,
    0.9903926f, 0.9878511f, 0.9850156f, 0.9818880f, 0.9784702f, 0.9747641f, 0.9707720f, 0.9664964f,
    0.9619398f, 0.9571049f, 0.9519946f, 0.9466122f, 0.9409606f, 0.9350435f, 0.9288643f, 0.9224268f,
    0.9157348f, 0.9087924f, 0.9016038f, 0.8941732f, 0.8865052f, 0.8786044f, 0.8704756f, 0.8621235f,
    0.8535534f, 0.8447703f, 0.8357795f, 0.8265864f, 0.8171966f, 0.8076158f, 0.7978497f, 0.7879041f,
    0.7777851f, 0.7674988f, 0.7570514f, 0.7464491f, 0.7356984f, 0.7248057f, 0.7137775f, 0.7026207f,
    0.6913417f, 0.6799475f, 0.6684449f, 0.6568409f, 0.6451423f, 0.6333564f, 0.6214901f, 0.6095506f,
    0.5975452f, 0.5854809f, 0.5733652f, 0.5612053f, 0.5490086f, 0.5367823f, 0.5245338f, 0.5122706f,
    0.5000000f, 0.4877294f, 0.4754662f, 0.4632177f, 0.4509914f, 0.4387947f, 0.4266348f, 0.4145191f,
    0.4024548f, 0.3904494f, 0.3785099f, 0.3666436f, 0.3548577f, 0.3431591f, 0.3315551f, 0.3200525f,
    0.3086583f, 0.2973793f, 0.2862225f, 0.2751943f, 0.2643016f, 0.2535509f, 0.2429486f, 0.2325012f,
    0.2222149f, 0.2120959f, 0.2021503f, 0.1923842f, 0.1828034f, 0.1734136f, 0.1642205f, 0.1552297f,
    0.1464466f, 0.1378765f, 0.1295244f, 0.1213956f, 0.1134948f, 0.1058268f, 0.0983962f, 0.0912076f,
    0.0842652f, 0.0775732f, 0.0711357f, 0.0649565f, 0.0590394f, 0.0533878f, 0.0480054f, 0.0428951f,
    0.0380602f, 0.0335036f, 0.0292280f, 0.0252359f, 0.0215298f, 0.0181120f, 0.0149844f, 0.0121489f,
    0.0096074f, 0.0073612f, 0.0054117f, 0.0037602f, 0.0024076f, 0.0013548f, 0.0006023f, 0.0001506f,
};

/* 8 Radix-2 stage twiddle steps: cos(-pi / 2^s), sin(-pi / 2^s) in Flash `.rodata` */
static const double k_tw_cos[8] = {
    -1.000000000000000,  0.000000000000000,  0.707106781186548,  0.923879532511287,
     0.980785280403230,  0.995184726672197,  0.998795456205172,  0.999698818696204,
};
static const double k_tw_sin[8] = {
     0.000000000000000, -1.000000000000000, -0.707106781186548, -0.382683432365090,
    -0.195090322016128, -0.098017140329561, -0.049067674327418, -0.024541228522912,
};

/* ==================== O(1) Recursive STA/LTA ==================== */
void xf_stalta_init(xf_stalta_ctx_t *ctx, float fs_hz, float trigger_ratio) {
    if (ctx == NULL) {
        return;
    }
    memset(ctx, 0, sizeof(xf_stalta_ctx_t));
    float fs = (fs_hz > 1.0f) ? fs_hz : (float)XF_MEMS_SAMPLE_RATE_HZ;
    ctx->alpha_sta     = 1.0f - expf(-1.0f / (0.1f * fs)); /* 0.1 s short window */
    ctx->alpha_lta     = 1.0f - expf(-1.0f / (1.0f * fs)); /* 1.0 s long window  */
    ctx->trigger_ratio = (trigger_ratio > 1.2f) ? trigger_ratio : 3.0f;
    ctx->detox_ratio   = 1.4f;
    uint32_t w_samples = (uint32_t)(0.5f * fs);            /* 0.5 s LTA background warm-up */
    ctx->warmup_left   = (w_samples > 65535UL) ? 65535U : (uint16_t)w_samples;
}

bool xf_stalta_step(xf_stalta_ctx_t *ctx, float accel_dyn_g, uint32_t now_tick_ms) {
    if (ctx == NULL) {
        return false;
    }
    float e = accel_dyn_g * accel_dyn_g;
    if (!ctx->initialized) {
        ctx->sta_energy  = e;
        ctx->lta_energy  = (e > 1e-8f) ? e : 1e-8f;
        ctx->initialized = true;
        if (ctx->warmup_left > 0U) {
            ctx->warmup_left--;
        }
        return false;
    }

    ctx->sta_energy += ctx->alpha_sta * (e - ctx->sta_energy);
    if (ctx->warmup_left > 0U) {
        ctx->lta_energy += ctx->alpha_lta * (e - ctx->lta_energy);
        if (ctx->lta_energy < 1e-8f) {
            ctx->lta_energy = 1e-8f;
        }
        ctx->warmup_left--;
        return false;
    }

    /* Freeze LTA update during active trigger so true P-wave onset is not immediately swallowed */
    if (!ctx->in_event) {
        ctx->lta_energy += ctx->alpha_lta * (e - ctx->lta_energy);
        if (ctx->lta_energy < 1e-8f) {
            ctx->lta_energy = 1e-8f;
        }
    }

    float ratio = ctx->sta_energy / (ctx->lta_energy + 1e-8f);
    if (!ctx->in_event && ratio >= ctx->trigger_ratio) {
        ctx->in_event        = true;
        ctx->trigger_tick_ms = now_tick_ms;
        ctx->event_count++;
        return true;
    }
    if (ctx->in_event && ratio < ctx->detox_ratio) {
        ctx->in_event = false;
    }
    return false;
}

uint32_t xf_stalta_compute_tx_delay_ms(const xf_stalta_ctx_t *ctx, uint32_t tx_ready_tick_ms) {
    if (ctx == NULL) {
        return 0UL;
    }
    uint32_t delta = tx_ready_tick_ms - ctx->trigger_tick_ms;
    return (delta <= XF_REL_TX_DELAY_MAX_MS) ? delta : XF_REL_TX_DELAY_MAX_MS;
}

/* ==================== In-Place 256-Point Radix-2 Cooley-Tukey FFT ==================== */
static void fft256_radix2_inplace(float re[XF_RFFT_N], float im[XF_RFFT_N]) {
    /* 1. Bit-reversal permutation */
    uint16_t j = 0U;
    for (uint16_t i = 0U; i < XF_RFFT_N; ++i) {
        if (i < j) {
            float tr = re[i]; re[i] = re[j]; re[j] = tr;
            float ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
        uint16_t bit = XF_RFFT_N >> 1U;
        while ((bit > 0U) && ((j & bit) != 0U)) {
            j ^= bit;
            bit >>= 1U;
        }
        j ^= bit;
    }

    /* 2. 8 Radix-2 butterfly stages (double-precision twiddle rotation avoids float phase drift) */
    for (uint8_t stage = 0U; stage < 8U; ++stage) {
        uint16_t half = (uint16_t)(1U << stage);
        uint16_t step = (uint16_t)(half << 1U);
        double w_step_r = k_tw_cos[stage];
        double w_step_i = k_tw_sin[stage];

        for (uint16_t k = 0U; k < XF_RFFT_N; k = (uint16_t)(k + step)) {
            double wr = 1.0;
            double wi = 0.0;
            for (uint16_t m = 0U; m < half; ++m) {
                uint16_t idx0 = (uint16_t)(k + m);
                uint16_t idx1 = (uint16_t)(idx0 + half);

                float tr = (float)(wr * (double)re[idx1] - wi * (double)im[idx1]);
                float ti = (float)(wr * (double)im[idx1] + wi * (double)re[idx1]);

                float u_r = re[idx0];
                float u_i = im[idx0];
                re[idx0] = u_r + tr;
                im[idx0] = u_i + ti;
                re[idx1] = u_r - tr;
                im[idx1] = u_i - ti;

                double next_wr = wr * w_step_r - wi * w_step_i;
                wi = wr * w_step_i + wi * w_step_r;
                wr = next_wr;
            }
        }
    }
}

bool xf_rfft256_extract_dom_freq(const float *samples,
                                 uint16_t len,
                                 float fs_hz,
                                 bool enable_quiet_gate,
                                 float quiet_rms_th_g,
                                 float *out_dom_hz,
                                 float *out_kurtosis) {
    if (out_dom_hz != NULL) {
        *out_dom_hz = 0.0f;
    }
    if (out_kurtosis != NULL) {
        *out_kurtosis = 0.0f;
    }
    if (samples == NULL || len < XF_RFFT_N || !(fs_hz > 0.0f)) {
        return false;
    }

    /* Select highest-energy 256-sample sub-window when len > 256 (captures early blast bursts) */
    uint16_t best_off = 0U;
    if (len > XF_RFFT_N) {
        float best_energy = -1.0f;
        for (uint16_t off = 0U; (uint32_t)off + XF_RFFT_N <= (uint32_t)len; off = (uint16_t)(off + 64U)) {
            float m = 0.0f;
            for (uint16_t i = 0U; i < XF_RFFT_N; ++i) {
                m += samples[off + i];
            }
            m /= (float)XF_RFFT_N;
            float e = 0.0f;
            for (uint16_t i = 0U; i < XF_RFFT_N; ++i) {
                float d = samples[off + i] - m;
                e += d * d;
            }
            if (e > best_energy) {
                best_energy = e;
                best_off    = off;
            }
        }
    }

    const float *x = &samples[best_off];

    /* Compute mean, variance, RMS and excess kurtosis */
    float mean = 0.0f;
    for (uint16_t i = 0U; i < XF_RFFT_N; ++i) {
        mean += x[i];
    }
    mean /= (float)XF_RFFT_N;

    double m2 = 0.0;
    double m4 = 0.0;
    for (uint16_t i = 0U; i < XF_RFFT_N; ++i) {
        double d  = (double)(x[i] - mean);
        double d2 = d * d;
        m2 += d2;
        m4 += d2 * d2;
    }
    m2 /= (double)XF_RFFT_N;
    m4 /= (double)XF_RFFT_N;

    float rms = (float)sqrt(m2);
    float excess_kurt = (m2 > 1e-16) ? (float)(m4 / (m2 * m2) - 3.0) : 0.0f;
    if (out_kurtosis != NULL) {
        *out_kurtosis = excess_kurt;
    }

    if (rms < 1e-7f) {
        return false;
    }

    /* Brienz 2025 quiet-gating: reject truck/rockfall/slip-polluted ambient windows */
    if (enable_quiet_gate) {
        float rms_th = (quiet_rms_th_g > 0.0f) ? quiet_rms_th_g : XF_QUIET_GATE_RMS_DEF_G;
        if (rms > rms_th || excess_kurt > XF_QUIET_GATE_KURT_MAX) {
            return false;
        }
    }

    /* Apply periodic Hann window into 2.0 KB stack workspace */
    float re[XF_RFFT_N];
    float im[XF_RFFT_N];
    for (uint16_t i = 0U; i < XF_RFFT_N; ++i) {
        re[i] = (x[i] - mean) * k_hann256[i];
        im[i] = 0.0f;
    }

    fft256_radix2_inplace(re, im);

    /* Find dominant magnitude peak across bins [2 .. 126] (avoids DC bin-1 Hann skirt) */
    uint16_t k_star = 2U;
    float    max_mag = -1.0f;
    for (uint16_t k = 2U; k <= 126U; ++k) {
        float mag = sqrtf(re[k] * re[k] + im[k] * im[k]);
        if (mag > max_mag) {
            max_mag = mag;
            k_star  = k;
        }
    }
    if (max_mag <= 1e-12f) {
        return false;
    }

    /* 3-point log-parabolic peak interpolation */
    float mag_m1 = sqrtf(re[k_star - 1U] * re[k_star - 1U] + im[k_star - 1U] * im[k_star - 1U]);
    float mag_0  = max_mag;
    float mag_p1 = sqrtf(re[k_star + 1U] * re[k_star + 1U] + im[k_star + 1U] * im[k_star + 1U]);

    float la = logf(mag_m1 + 1e-12f);
    float lb = logf(mag_0  + 1e-12f);
    float lc = logf(mag_p1 + 1e-12f);
    float denom = la - 2.0f * lb + lc;
    float delta = (fabsf(denom) > 1e-9f) ? (0.5f * (la - lc) / denom) : 0.0f;
    if (delta > 0.5f) {
        delta = 0.5f;
    } else if (delta < -0.5f) {
        delta = -0.5f;
    }

    if (out_dom_hz != NULL) {
        *out_dom_hz = ((float)k_star + delta) * (fs_hz / (float)XF_RFFT_N);
    }
    return true;
}

/* ==================== Dynamic 2nd-Order Butterworth 12 Hz HPF ==================== */
typedef struct {
    float b0, b1, b2, a1, a2;
    float z1, z2;
} hpf_biquad_t;

static void hpf_biquad_init(hpf_biquad_t *f, float fc_hz, float fs_hz) {
    float k     = tanf((float)M_PI * fc_hz / fs_hz);
    float k2    = k * k;
    float sqrt2 = 1.41421356f;
    float denom = 1.0f + sqrt2 * k + k2;
    f->b0 =  1.0f / denom;
    f->b1 = -2.0f / denom;
    f->b2 =  1.0f / denom;
    f->a1 =  2.0f * (k2 - 1.0f) / denom;
    f->a2 =  (1.0f - sqrt2 * k + k2) / denom;
    f->z1 =  0.0f;
    f->z2 =  0.0f;
}

static float hpf_biquad_step(hpf_biquad_t *f, float x) {
    float y = f->b0 * x + f->z1;
    f->z1 = f->b1 * x - f->a1 * y + f->z2;
    f->z2 = f->b2 * x - f->a2 * y;
    return y;
}

/* ==================== 6-D White-Box 4-Branch Wakeup Window Classifier ==================== */
void xf_classify_wakeup_window_ex(const xf_judge_window_input_t *in,
                                  float accel_fs_hz,
                                  xf_judge_window_result_t *out) {
    if (in == NULL || out == NULL) {
        return;
    }

    float fs = (accel_fs_hz > 10.0f) ? accel_fs_hz : (float)XF_MEMS_SAMPLE_RATE_HZ;

    out->event_class          = EVT_QUIET_NOISE;
    out->pga_mg               = 0U;
    out->hf_energy_ratio      = 0.0f;
    out->tail_decay_ratio     = 1.0f;
    out->dom_freq_hz          = 0.0f;
    out->residual_crack_mm    = 0.0f;
    out->tail_crack_rate_mm_s = 0.0f;
    out->excess_kurtosis      = 0.0f;
    out->rise_time_s          = 0.0f;
    out->natural_ms_impulses  = 0U;

    /* 1. Compute dynamic acceleration 6-D time-frequency metrics */
    hpf_biquad_t hpf;
    hpf_biquad_init(&hpf, 12.0f, fs);

    float    total_energy   = 1e-9f;
    float    hf_energy      = 0.0f;
    float    peak_g         = 0.0f;
    uint16_t peak_idx       = 0U;
    float    block_sq_sum[8] = {0.0f};
    uint16_t block_cnt[8]    = {0U};
    uint16_t zero_crossings  = 0U;
    float    prev_centered   = 0.0f;

    float mean_acc = 0.0f;
    if (in->accel_mag_dyn_g != NULL && in->accel_len > 0U) {
        for (uint16_t i = 0U; i < in->accel_len; ++i) {
            mean_acc += in->accel_mag_dyn_g[i];
        }
        mean_acc /= (float)in->accel_len;
    }

    double m2_sum = 0.0;
    double m4_sum = 0.0;
    if (in->accel_mag_dyn_g != NULL && in->accel_len > 0U) {
        for (uint16_t i = 0U; i < in->accel_len; ++i) {
            float a     = in->accel_mag_dyn_g[i];
            float abs_a = fabsf(a);
            if (abs_a > peak_g) {
                peak_g   = abs_a;
                peak_idx = i;
            }

            float centered = a - mean_acc;
            float hp       = hpf_biquad_step(&hpf, centered);
            float c2       = centered * centered;

            total_energy += c2;
            hf_energy    += hp * hp;
            m2_sum       += (double)c2;
            m4_sum       += (double)c2 * (double)c2;

            uint16_t blk = (uint16_t)(((uint32_t)i * 8UL) / (uint32_t)in->accel_len);
            if (blk < 8U) {
                block_sq_sum[blk] += c2;
                block_cnt[blk]++;
            }

            if (i > 0U && ((centered >= 0.0f && prev_centered < 0.0f) ||
                           (centered < 0.0f && prev_centered >= 0.0f))) {
                ++zero_crossings;
            }
            prev_centered = centered;
        }
    }

    float pga_mg_f = peak_g * 1000.0f;
    out->pga_mg          = (pga_mg_f > 65535.0f) ? 65535U : (uint16_t)(pga_mg_f + 0.5f);
    out->hf_energy_ratio = hf_energy / total_energy;
    out->rise_time_s     = (float)peak_idx / fs;

    if (in->accel_len > 1U) {
        double m2 = m2_sum / (double)in->accel_len;
        double m4 = m4_sum / (double)in->accel_len;
        out->excess_kurtosis = (m2 > 1e-16) ? (float)(m4 / (m2 * m2) - 3.0) : 0.0f;

        /* Count impulsive natural micro-fracture peaks (> 3.5 * rms with 80 ms refractory) */
        float win_rms = (float)sqrt(m2);
        float impulse_th = 3.5f * win_rms;
        uint16_t refr_samples = (uint16_t)(0.08f * fs);
        if (refr_samples < 1U) {
            refr_samples = 1U;
        }
        uint16_t last_imp_i = 0U;
        bool     have_imp   = false;
        if (win_rms > 1e-4f && in->accel_mag_dyn_g != NULL) {
            for (uint16_t i = 0U; i < in->accel_len; ++i) {
                if (fabsf(in->accel_mag_dyn_g[i] - mean_acc) > impulse_th) {
                    if (!have_imp || (uint16_t)(i - last_imp_i) >= refr_samples) {
                        out->natural_ms_impulses++;
                        last_imp_i = i;
                        have_imp   = true;
                    }
                }
            }
        }

        /* Fallback ZCR frequency, overridden below by exact 256-pt Hann RFFT when len >= 256 */
        float duration_s = (float)in->accel_len / fs;
        out->dom_freq_hz = ((float)zero_crossings / 2.0f) / duration_s;

        if (in->accel_len >= XF_RFFT_N) {
            float rfft_hz = 0.0f;
            if (xf_rfft256_extract_dom_freq(in->accel_mag_dyn_g, in->accel_len, fs, false, 0.0f, &rfft_hz, NULL)) {
                out->dom_freq_hz = rfft_hz;
            }
        }
    }

    float max_blk_rms = 1e-6f;
    for (uint8_t b = 0U; b < 5U; ++b) {
        if (block_cnt[b] > 0U) {
            float rms_b = sqrtf(block_sq_sum[b] / (float)block_cnt[b]);
            if (rms_b > max_blk_rms) {
                max_blk_rms = rms_b;
            }
        }
    }
    uint32_t tail_n = (uint32_t)block_cnt[5] + (uint32_t)block_cnt[6] + (uint32_t)block_cnt[7];
    float tail_rms = (tail_n > 0UL)
                         ? sqrtf((block_sq_sum[5] + block_sq_sum[6] + block_sq_sum[7]) / (float)tail_n)
                         : 0.0f;
    out->tail_decay_ratio = tail_rms / max_blk_rms;

    /* 2. Compute crack residual displacement and ongoing tail rate */
    if (in->crack_len >= 4U && in->crack_series_mm != NULL) {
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

    /* 3. Priority #1: Wire-Break Physical Cause Discrimination */
    if (in->wire_break_sw_active) {
        float max_pre_snap_jump = 0.0f;
        if (in->crack_series_mm != NULL) {
            for (uint16_t k = 0U; k < in->crack_len; ++k) {
                float d = in->crack_series_mm[k] - in->pre_wake_crack_mm;
                if (d > max_pre_snap_jump) {
                    max_pre_snap_jump = d;
                }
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

    /* 4. Priority #2: High-Frequency OR Fast-Decay Attenuated Blast vs Blast-Induced Slip */
    bool is_high_freq_transient = (out->pga_mg >= 15U) &&
                                  (out->hf_energy_ratio >= 0.50f || out->dom_freq_hz >= 12.0f) &&
                                  (out->tail_decay_ratio <= 0.35f);

    /* V2.0.1 (Erzberg real-mine validation): multi-hole delayed blasts attenuated over 180-550 m
     * of rock mass can shift down to 5.0-12.0 Hz (HF ratio 0.08-0.49), yet still exhibit ultra-fast
     * impulse decay (tail_decay <= 0.15) with near-zero elastic residual crack & zero tilt change. */
    bool is_attenuated_blast_pulse = (out->pga_mg >= 15U) &&
                                     (out->dom_freq_hz >= 5.0f) &&
                                     (out->tail_decay_ratio <= 0.15f) &&
                                     (fabsf(out->residual_crack_mm) < 0.30f) &&
                                     (fabsf(out->tail_crack_rate_mm_s) < 0.05f) &&
                                     (tilt_delta_deg < 0.15f);

    if (is_high_freq_transient || is_attenuated_blast_pulse) {
        if (fabsf(out->residual_crack_mm) >= 2.0f || out->tail_crack_rate_mm_s >= 0.15f || tilt_delta_deg >= 0.30f) {
            out->event_class = EVT_BLAST_INDUCED_SLIP;
        } else {
            out->event_class         = EVT_BLAST_IMPULSE;
            out->natural_ms_impulses = 0U;
        }
        return;
    }

    /* 5. Priority #3 (V2.0): Heavy Haul-Truck / Machinery Continuous Vibration (0.3-7.5 Hz) Suppression */
    bool is_haul_truck_rumble = (out->pga_mg >= 10U && out->pga_mg < 250U) &&
                                (out->dom_freq_hz >= 0.3f && out->dom_freq_hz <= 7.5f) &&
                                (out->hf_energy_ratio < 0.30f) &&
                                (out->tail_decay_ratio >= 0.36f) &&
                                (out->excess_kurtosis < 3.5f) &&
                                (fabsf(out->residual_crack_mm) < 0.25f) &&
                                (fabsf(out->tail_crack_rate_mm_s) < 0.04f) &&
                                (tilt_delta_deg < 0.10f);

    if (is_haul_truck_rumble) {
        out->event_class         = EVT_HAUL_TRUCK_NOISE;
        out->natural_ms_impulses = 0U;
        return;
    }

    /* 6. Priority #4: Low-frequency genuine deformation or impulsive rock micro-fracture swarm */
    if (fabsf(out->residual_crack_mm) >= 0.5f || fabsf(out->tail_crack_rate_mm_s) >= 0.05f ||
        tilt_delta_deg >= 0.15f || out->pga_mg >= 20U) {
        out->event_class = EVT_REAL_SHEAR_CREEP;
    } else {
        out->event_class = EVT_QUIET_NOISE;
    }
}

void xf_classify_wakeup_window(const xf_judge_window_input_t *in, xf_judge_window_result_t *out) {
    xf_classify_wakeup_window_ex(in, (float)XF_MEMS_SAMPLE_RATE_HZ, out);
}
