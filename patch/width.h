/* Diamond Sound Engine™ (DSE). Copyright (c) 2026 Diamond Bond
 * SPDX-License-Identifier: GPL-3.0-only
 *
 * Additional terms under GPLv3 section 7(b) and 7(c): preserve this notice
 * and the line below in this material and in the Appropriate Legal Notices
 * displayed by works containing it. Mark changed versions as changed, and
 * do not misrepresent their origin.
 *
 * "Contains the Diamond Sound Engine (DSE) by Diamond Bond,
 * https://github.com/DiamondBond/q2-pod" */

/* Modified for shared Smart Width and Dynamics analysis and dithered pauses. */
#ifndef Q2_WIDTH_H
#define Q2_WIDTH_H

static inline float unit(float x) { return x > 0 ? (x < 1 ? x : 1) : 0; }

/* A fade can reach the MIPS FPU's subnormal range when squared or
 * multiplied by a nearly zero FFT coefficient. Flush below -300 dBFS
 * before windowing and again on the inputs to the power detectors. */
static const float spatial_floor = 1e-15f;
static inline float analysis_sample(float v) { return __builtin_fabsf(v) < spatial_floor ? 0 : v; }
static inline float smooth_level(float y) {
    y = unit(y);
    return y * y * (3 - 2 * y);
}

/* Follow input power and its peak with the same 200 ms decay. Using both
 * channels together keeps the ratio independent of gain and pan. */
static inline void dynamics_measure(dynamics_meter *m, const float *a, unsigned n, float decay) {
    float sum = 0, top = 0;
    for (unsigned i = 0; i < n; ++i) {
        float l = analysis_sample(a[2 * i]), r = analysis_sample(a[2 * i + 1]);
        float p = l * l + r * r;
        sum += p;
        if (p > top) top = p;
    }
    float p = sum / n;
    m->mean += decay * (p - m->mean);
    m->peak += decay * (p - m->peak);
    if (m->peak < top) m->peak = top;
    /* Compare about 14 ms with 200 ms. A sustained level drop gives the
     * next entrance its own reference even without a gap between tracks. */
    m->recent += 14 * decay * (p - m->recent);
    if (m->peak < 1e-18f || m->recent < .02f * m->mean) *m = (dynamics_meter){ 0 };
}

/* Scale the lift alone. Ease from Low at an 8 dB crest to one quarter
 * of Low at 16 dB. The ratio is squared, so no logarithm is needed. */
static inline float dynamics_auto(const dynamics_meter *m) {
    float ratio = m->mean / (m->peak + 1e-20f);
    return .05f + .15f * smooth_level((ratio - .025f) / .135f);
}

/* Mean power per channel at -93 dBFS, just above 16-bit dither.
 * Scale by the weight of the time or frequency sum. */
static const float quiet_power = 5e-10f;

/* Measure the whole mix above the bass. (L-R)^2 / (L^2+R^2) is zero
 * for mono, .40 for a side half as loud as the centre, one for equal
 * mid and side power. Normalise each hop first so a loud passage can't
 * set the width of a quiet one that follows. Start Auto at half scale.
 * A dithered pause must leave the next entrance at that same setting. */
static inline void width_measure(width_meter *m, float difference, float total, float weight) {
    if (!(total > quiet_power * weight)) {
        *m = (width_meter){ 0 };
        return;
    }
    /* Keep even a long mono passage clear of subnormals. */
    float share = difference > 1e-7f * total ? difference / total : 1e-7f;
    if (!m->share) m->share = share, m->average = .40f;
    m->share += .10f * (share - m->share);
    m->average += (share - m->average) / 128;
}

/* Ease off near mono and before the sides reach the centre's level.
 * Auto uses the slower average to choose a fraction of the room's limit.
 * The faster check applies to both choices, before per-band protection. */
static inline float width_scale(const width_meter *m, int automatic) {
    float scale = smooth_level((m->share - .04f) / .06f) * smooth_level((.80f - m->share) / .20f);
    if (automatic)
        scale *=
            smooth_level((m->average - .04f) / .16f) * smooth_level((.60f - m->average) / .40f);
    /* Don't carry vanishing products of the two curves into the FFT. */
    return scale > 1e-6f ? scale : 0;
}

/* One coherent source in a diffuse stereo bed. Normalise by total power
 * before squaring. A single pan has rank one, even at the left or right
 * edge. An already wide recording has little common signal left. */
typedef struct {
    float common, rank, detail;
    float mid, side, pan, phase;
} width_image;

static inline width_image width_analyse(float ll, float rr, float re, float im) {
    float scale = 1 / (ll + rr + 1e-15f);
    float a = analysis_sample(2 * re * scale);
    float b = analysis_sample((ll - rr) * scale);
    float c = analysis_sample(2 * im * scale);
    float r = unit(__builtin_sqrtf(a * a + b * b + c * c));
    float detail = smooth_level((.96f - r) / .38f) * smooth_level((a - .08f) / .40f);
    /* The source estimate stays defined for equal independent inputs. */
    float k = 1 / (1 + r);
    return (width_image){ a, r, detail, (r + a) * k, (r - a) * k, b * k, c * k };
}

#endif
