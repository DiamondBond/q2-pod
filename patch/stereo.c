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

/* The stereo stage in hciplayer, after EQ, Mono Audio and Swap L/R. */
#include "peq.h"

void stereo_reset(stereo_dsp *d, int rate) {
    *d = (stereo_dsp){ 0 };
    xfeed_reset(&d->feed, rate);
    if (!d->feed.rate) return;
    /* A 150 Hz high shelf at 150% width has its pole at 150 * 1.5^(1/4) Hz.
     * The small-angle approximation to tan(pi * Hz / rate) suffices even at 8 kHz. */
    d->shelf = 3.14159265f * 166 / rate;
    d->norm = 1 / (1 + d->shelf * (1.41421356f + d->shelf));
    d->follow = 40.0f / rate; /* 25 ms */
    /* Band pass from about 1 to 4 kHz, with unity gain at 2 kHz. */
    d->focus_g = 3.14159265f * 2000 / rate;
    d->focus_norm = 1 / (1 + d->focus_g * (1.5f + d->focus_g));
}

static void slide(stereo_ramp *r, int choice, float to, int frames) {
    r->choice = choice;
    r->to = to;
    r->left = r->mix == to ? 0 : frames;
    if (r->left)
        r->step = (to - r->mix) / frames;
    else
        r->mix = to;
}

static inline float advance(stereo_ramp *r) {
    /* Counting back from the target avoids accumulating roundoff in long slides. */
    if (r->left) {
        --r->left;
        r->mix = r->to - r->step * r->left;
    }
    return r->mix;
}

static inline void widen(float *a, float own, float mix) {
    float l = a[0], r = a[1];
    if (!__builtin_isfinite(l)) l = 0;
    if (!__builtin_isfinite(r)) r = 0;
    a[0] = own * l + mix * r;
    a[1] = own * r + mix * l;
}

/* Scale the side (L-R) relative to the centre (L+R). Above 100%, attenuate the centre.
 * The absolute weights sum to at most one. Slide both weights, since deriving the cut
 * from the mix as it changes sign would bring a hard-panned instrument to full volume. */
static void width_run(stereo_dsp *d, float *a, unsigned frames) {
    for (; frames && (d->width.left || d->cross.left); --frames, a += 2)
        widen(a, 1 - advance(&d->width), advance(&d->cross));
    if (!d->width.mix) return;
    float own = 1 - d->width.mix, mix = d->cross.mix;
    for (float *end = a + 2 * frames; a < end; a += 2) widen(a, own, mix);
}

static inline float sample(float x) {
    float v = __builtin_fabsf(x);
    return v > 1e-20f && v < 1e6f ? x : 0;
}

static inline float peak(float l, float r) {
    l = __builtin_fabsf(l);
    r = __builtin_fabsf(r);
    return l > r ? l : r;
}

/* Follow a hit at once, then let its peak fall slowly for 30 ms and quickly after that, so a
 * softer hit in a roll stands out too. A note above about 33 Hz reaches its peak again before
 * then, so it stays on the slow release. */
static inline float dynamics_lift(stereo_dsp *d, float top, float amount) {
    stereo_history *h = &d->history;
    if (top < 0.001f) top = 0.001f; /* don't lift a noise floor */
    if (top > 1) top = 1;
    int fast = !h->wait;
    if (!fast) --h->wait;

    /* Above half scale, cap both the rise needed and the fall between bass peaks.
     * A small attack can then stand out on a loud master without lifting every cycle. */
    float fall = 0.5f * (h->peak > 0.5f ? 0.5f : h->peak);
    h->peak -= (fast ? 4 * h->peak : fall) * d->follow;
    if (top > h->peak) {
        h->peak = top;
        /* ponytail: fixed 30 ms, misses hits under 40 ms apart, can lift notes under 33 Hz */
        h->wait = 3 * d->feed.rate / 100;
    }
    if (h->body < 0.001f) h->body = 0.001f;
    float edge = h->body + 0.25f * (h->body > 0.5f ? 0.5f : h->body);
    h->body += (h->peak - h->body) * (fast ? 2 * d->follow : d->follow);

    /* Keep the tightest headroom until the attack ends. A full-scale hit mustn't
     * lift its own decay. For a peak p the output is at most p * (2 - p) <= 1. */
    if (h->peak <= edge) {
        h->hit = h->wide = 0;
        return 0;
    }
    if (h->peak > h->hit) h->hit = h->peak;
    if (h->peak < 2 * edge) amount *= 2 * (h->peak - edge) / h->peak;
    return amount > 1 - h->hit ? 1 - h->hit : amount;
}

/* The extra side for a second-order shelf. Two trapezoidal integrators keep the
 * low corner accurate even at 384 kHz. At full width the numerator is
 * 1.5 s^2 + sqrt(3) s + 1 over s^2 + sqrt(2) s + 1. Blend in just the difference. */
static inline float extra_side(stereo_dsp *d, float side, int focus) {
    stereo_history *h = &d->history;
    float g = d->shelf;
    float high = (side - h->bass - (1.41421356f + g) * h->band) * d->norm;
    float band = h->band + g * high;
    h->band = band + g * high;
    h->bass += 2 * g * band;
    if (!focus) h->band = sample(h->band), h->bass = sample(h->bass);
    return high + 0.63567449f * band; /* 2 * (sqrt(3) - sqrt(2)) */
}

/* The shelf's two integrators again, this time taking the band output. */
static inline float presence(const stereo_dsp *d, width_band *b, float x, float *top) {
    float g = d->focus_g;
    float high = (x - b->low - (1.5f + g) * b->band) * d->focus_norm;
    float band = b->band + g * high;
    b->band = band + g * high;
    b->low += 2 * g * band;
    *top = high;
    return 1.5f * band;
}

/* The low state integrates the band. Its change over a few frames gives
 * the band average up to a common scale, at about 8 kHz for the detector. */
static float band_step(width_band *b) {
    float x = b->low - b->last;
    b->last = b->low;
    return __builtin_fabsf(x) < 1e-12f ? 0 : x;
}

/* First strong peak in the normalised autocorrelation of the centre.
 * Interpolate between lags to distinguish a small bend from a steady note. */
static float lead_period(const float *wave) {
    float prev = 0, peak = 1;
    for (int lag = 1; lag <= LEAD_LAGS; ++lag) {
        float cross = 0, power = 1e-6f;
#ifdef __clang__
#pragma clang loop unroll_count(8)
#endif
        for (int i = 0; i < LEAD_LAGS; ++i) {
            float a = wave[i], b = wave[i + lag];
            cross += a * b;
            power += a * a + b * b;
        }
        float r = 2 * cross / power;
        if (lag > 1 && peak > .7f && peak > prev && peak >= r) {
            if (lag < 11) return 0; /* periods below 10 samples, above about 800 Hz */
            return lag - 1 + .5f * (r - prev) / ((peak - prev) + (peak - r));
        }
        prev = peak;
        peak = r;
    }
    return 0;
}

static void measure(width_energy *p, float mid, float side) {
    if (__builtin_fabsf(mid) < 1e-12f) mid = 0;
    if (__builtin_fabsf(side) < 1e-12f) side = 0;
    p->mid += mid * mid;
    p->side += side * side;
    p->cross += mid * side;
}

static float correlation(float a, float b, float cross) {
    return a > 1e-10f && b > 1e-10f && __builtin_fabsf(cross) > 1e-15f ? (cross * cross) / (a * b)
                                                                       : 0;
}

/* Use one ramp clock for all three bands. */
static inline float weight(const width_range *r, int left) { return r->to - left * r->step; }

static void width_slide(width_range *r, int left, float to, int frames) {
    r->step = frames ? (to - weight(r, left)) / frames : 0;
    r->to = to;
}

/* Follow the stereo balance over about 45 ms. Independent parts can
 * coincide for a few cycles. A panned source keeps the same signed
 * projection of side onto mid. Still catch a new pan in one window. */
static void width_target(width_range *r, int left, int frames, float delay) {
    width_energy p = r->energy;
    r->energy = (width_energy){ 0 };
    float pan = correlation(p.mid, p.side, p.cross);
    width_energy *q = &r->recent;
    if (p.mid > 1e-10f && p.side > 1e-10f) {
        q->mid += .125f * (p.mid - q->mid);
        q->side += .125f * (p.side - q->side);
        q->cross += .125f * (p.cross - q->cross);
        if (__builtin_fabsf(q->cross) < 1e-15f) q->cross = 0;
    } else
        *q = (width_energy){ 0 };
    float target = 0;
    if (q->side < .8f * q->mid) {
        float projection = q->cross / q->mid;
        float bias = 32 * projection * projection;
        float bound = bias > pan ? bias : pan;
        if (delay > bound) bound = delay;
        target = (.8f - q->side / q->mid) * 3;
        if (target > (.7f - bound) * 3) target = (.7f - bound) * 3;
        if (target > 1) target = 1;
        if (target < 0) target = 0;
    }
    float mix = weight(r, left);
    mix += (target > mix ? .25f : .125f) * (target - mix);
    if (pan > .97f || p.side > 4 * p.mid || mix < .001f) mix = 0;
    width_slide(r, left, mix, frames);
}

/* A lead near the centre repeats with a slowly moving pitch. Wait for two
 * such steps, then follow a held note and bridge short gaps between syllables.
 * A sung line and a solo instrument with vibrato can both qualify. */
static __attribute__((noinline)) void lead_step(width_focus *f, int stride, float high_mid,
                                                float high_side) {
    float pair = f->side.low + f->side.last;
    float mid = band_step(&f->centre), side = band_step(&f->side);
    /* Across a small interchannel delay the difference follows the
     * slope of the centre. Use the existing band integrator for it. */
    float slope = f->centre.band - f->last_band;
    f->last_band = f->centre.band;
    if (__builtin_fabsf(slope) > 1e-12f) {
        f->slope += slope * slope;
        f->delay += slope * side;
    }
    /* For longer delays test the low band at the midpoint of the
     * difference. The sum of two samples gives this cue extra weight. */
    f->low_delay += mid * pair;
    measure(&f->low.energy, f->centre.low, f->side.low);
    measure(&f->voice.energy, mid, side);
    measure(&f->high.energy, high_mid, high_side);
    f->wave[f->count++] = mid;
    enum { WINDOW = LEAD_LAGS / 2 };
    if (f->count % WINDOW) return;
    /* Update width every 6 ms. Keep four windows for pitch. */
    width_energy p = f->voice.energy;
    f->lead.mid += p.mid;
    f->lead.side += p.side;
    f->lead.cross += p.cross;
    float delay = 4 * correlation(f->slope, p.side, f->delay) - .25f;
    float bass = correlation(p.mid, f->low.energy.side, f->low_delay);
    /* A longer delay can leave the bass apparently narrow while the
     * two channels are already independent in the presence band. */
    if (f->voice.recent.side > .7f * f->voice.recent.mid) bass = 1;
    width_target(&f->low, f->left, stride * WINDOW, bass > delay ? bass : delay);
    width_target(&f->voice, f->left, stride * WINDOW, delay);
    width_target(&f->high, f->left, stride * WINDOW, delay);
    f->left = stride * WINDOW;
    f->slope = f->delay = f->low_delay = 0;
    if (f->count < 2 * LEAD_LAGS) return;
    float power = f->lead.mid;
    int centred = power > f->lead.side && __builtin_fabsf(f->lead.cross) < .25f * power;
    float period = centred ? lead_period(f->wave) : 0;
    float change = __builtin_fabsf(period - f->period);
    int follows = change < .1f * period;
    int moving = follows && change > .003f * period;
    /* Keep the lead's period across a gap. A different steady note can
     * follow its own previous window without belonging to that lead. */
    int same = f->hold && __builtin_fabsf(period - f->held_period) < .1f * period;
    if ((follows && same) || (moving && f->moving)) {
        f->held_period = period;
        f->hold = 16; /* about 400 ms */
    } else if (f->hold)
        --f->hold;
    f->moving = moving;
    f->period = period;
    float mix = f->trim.mix, target = f->hold ? .5f : 0;
    mix += (target - mix) * (target > mix ? .25f : .075f);
    slide(&f->trim, 1, mix > 1e-6f ? mix : 0, stride * f->count);
    f->lead = (width_energy){ 0 };
    f->count = 0;
}

static inline int focused(const width_focus *f) { return ramp_on(&f->trim) || f->left; }

/* Split only the extra side, reusing the lead detector's filter. Slight
 * overlap through the presence band keeps the crossovers smooth. At
 * equal weights the three parts add back to the original shelf. */
static inline float focus_side(stereo_dsp *d, float centre, float side, float amount, float shelf) {
    width_focus *f = &d->history.focus;
    float mid_high, high;
    presence(d, &f->centre, centre, &mid_high);
    float band = presence(d, &f->side, side, &high);
    if (++f->ticks >= (d->feed.rate + 4000) / 8000) {
        /* Clear the six integrators once a millisecond, well before
         * they can decay into denormals. The counter stops on fade-out. */
        if (!f->trim.choice || !(f->count & 7)) {
            d->history.bass = sample(d->history.bass);
            d->history.band = sample(d->history.band);
            f->centre.low = sample(f->centre.low);
            f->centre.band = sample(f->centre.band);
            f->side.low = sample(f->side.low);
            f->side.band = sample(f->side.band);
        }
        if (f->trim.choice) lead_step(f, f->ticks, mid_high, high);
        f->ticks = 0;
    }
    if (f->left) --f->left;
    float lo = weight(&f->low, f->left), hi = weight(&f->high, f->left);
    float mid = .6f * weight(&f->voice, f->left) + .2f * (lo + hi);
    float trim = advance(&f->trim) * (amount < .15f ? amount : .15f);
    return amount * (lo * shelf + (hi - lo) * high) + ((amount - trim) * mid - amount * lo) * band;
}

static inline __attribute__((always_inline)) void smart_frame(stereo_dsp *d, float *a, float *dry) {
    stereo_history *h = &d->history;
    float amount = advance(&h->smart);
    if (!amount) {
        if (dry) *dry = peak(a[0], a[1]);
        h->bass = h->band = 0;
        h->focus = (width_focus){ 0 };
        return;
    }
    float l = sample(a[0]), r = sample(a[1]), side = 0.5f * (l - r);
    int focus = focused(&h->focus);
    float shelf = extra_side(d, side, focus);
    float extra = focus ? focus_side(d, .5f * (l + r), side, amount, shelf) : amount * shelf;
    if (dry) {
        float top = peak(l, r);
        *dry = amount < 0.04f && top > 1 ? 1 + (top - 1) * (1 - 25 * amount) : 0;
    }
    a[0] = l + extra, a[1] = r - extra;
}

/* Spend only the part of the attack lift that widening hasn't supplied already.
 * Hold both peaks across zero crossings. Keep the full width even when the wider
 * peak alone exceeds the target, leaving overloads to the final linked limiter. */
static inline float shared_gain(stereo_history *h, float lift, float top) {
    /* Stored energy in the shelf can push a hit past its steady gain. Release
     * the measured excess over the remaining slide, including this frame. */
    if (!h->smart.choice && h->wide > h->hit) h->wide -= (h->wide - h->hit) / (h->smart.left + 1);
    if (top > h->wide) h->wide = top;
    if (h->wide <= h->hit) return 1 + lift;
    float target = h->hit * (1 + lift);
    return target > h->wide ? target / h->wide : 1;
}

/* Smart Width on its own, including the rest of a block after Dynamics slides off. */
static void smart_run(stereo_dsp *d, float *a, unsigned frames, float *dry) {
    stereo_history *h = &d->history;
    for (float *end = a + 2 * frames; a < end; a += 2) {
        /* Settled: keep the filter in registers. One range check on the result also catches a bad
         * sample before it reaches the state. The careful frame below handles that one. */
        if (!h->smart.left && h->smart.mix && !focused(&h->focus)) {
            const float amount = h->smart.mix, g = d->shelf, norm = d->norm;
            float bass = h->bass, band = h->band;
            /* Stop every 128 frames, so sample() below drops a decaying tail before denormals. */
            float *stop = end - a > 2 * 128 ? a + 2 * 128 : end;
            for (; a < stop; a += 2) {
                float l = a[0], r = a[1];
                float high = (0.5f * (l - r) - bass - (1.41421356f + g) * band) * norm;
                float mid = band + g * high, side = amount * (high + 0.63567449f * mid);
                float left = l + side, right = r - side, top = peak(left, right);
                if (!(top < 1e6f)) break;
                band = mid + g * high, bass += 2 * g * mid;
                a[0] = left, a[1] = right;
            }
            h->bass = sample(bass), h->band = sample(band);
            if (a == end) break;
        }
        smart_frame(d, a, dry);
        if (dry) ++dry;
        if (!h->smart.mix) break;
    }
}

/* Extrapolate from three points on one side of a candidate hit. The
 * weights sum to one and the weighted offsets to zero, so a constant
 * level or a linear slope has zero error. Unequal spacing avoids a null
 * every few kHz. The power-of-two ring also wraps negative offsets. */
static inline float prediction_error(const attack_guard *g, unsigned at, int step, int ear) {
    const float (*x)[2] = g->audio;
    unsigned mask = ATTACK_RING - 1;
    float predicted = .75f * x[(at + step) & mask][ear] + .625f * x[(at + 3 * step) & mask][ear] -
                      .375f * x[(at + 7 * step) & mask][ear];
    return __builtin_fabsf(x[at & mask][ear] - predicted);
}

/* Keep the same delay with Dynamics off. The 30 steps used for detection
 * fit in the ring even at 384 kHz, including the just-written sample. */
static inline float attack_frame(attack_guard *g, float *a, int step, float follow, int detect) {
    unsigned at = g->at, now = at - ATTACK_AHEAD * step;
    const float *c = g->audio[now & (ATTACK_RING - 1)];
    float threshold = 0;
    if (detect) {
        /* Always follow the recent crest, even when there is no lift. */
        threshold = 1.25f * g->high;
        float prior = 0;
        for (int i = 0; i < 2; ++i) {
            float old = prediction_error(g, now - 3 * step, -step, i);
            if (old > prior) prior = old;
        }
        g->high -= g->high * (.5f * follow);
        if (prior > g->high) g->high = prior;
        if (g->high < 1e-6f) g->high = 0;
    }
    if (g->fade) {
        if (g->rise < g->fade) ++g->rise;
        if (g->fall > 0) --g->fall;
        int wet = g->rise;
        if (g->fall >= 0 && g->fall < wet) wet = g->fall;
        g->mix = wet <= 0 ? 0 : wet == g->fade ? 1 : wet * g->scale;
    }
    float mix = g->mix;
    /* Prime for the first millisecond of a live 20 ms switch. */
    if (mix < 1) mix = mix > .05f ? (mix - .05f) / .95f : 0;
    for (int i = 0; i < 2; ++i) {
        g->audio[at][i] = a[i];
        a[i] = mix == 1 ? c[i] : a[i] + (c[i] - a[i]) * mix;
    }
    g->at = (at + 1) & (ATTACK_RING - 1);
    return threshold;
}

/* A bass note can start or stop sharply, but will still follow the
 * curve on one side. Require a departure on both sides in the same ear. */
static int attack_edge(const attack_guard *g, int step, float threshold, float body) {
    unsigned now = g->at - 1 - ATTACK_AHEAD * step;
    float high = 0;
    for (int i = 0; i < 2; ++i) {
        float p = prediction_error(g, now, -step, i);
        float q = prediction_error(g, now, step, i);
        float v = p < q ? p : q;
        if (v > high) high = v;
    }
    if (high <= .8f * body || high < threshold) return 0;
    /* Steady treble over a new bass note isn't a new treble attack. */
    const float *a = g->audio[(g->at - 1) & (ATTACK_RING - 1)];
    float future = peak(a[0], a[1]);
    for (int i = 4; i < ATTACK_AHEAD; i += 4) {
        const float *x = g->audio[(now + i * step) & (ATTACK_RING - 1)];
        float top = peak(x[0], x[1]);
        if (top > future) future = top;
    }
    return high >= .8f * future;
}

/* Only look ahead when Dynamics can add lift. Hold the decision across zero crossings. */
static inline float attack_lift(stereo_dsp *d, attack_guard *g, int step, float threshold,
                                float lift) {
    if (!lift) {
        g->hold = 0;
        return 0;
    }
    if (attack_edge(g, step, threshold, d->history.peak))
        g->hold = d->feed.rate / 40;
    else if (g->hold)
        --g->hold;
    if (g->hold >= d->feed.rate / 200) return lift;
    float remaining = g->hold * (5 * d->follow);
    return lift * (1 - g->mix * (1 - remaining));
}

/* Detect a hit on the input. Plain width only cuts, so it can follow the lift.
 * Smart Width can add level, so apply the shared gain after widening instead. */
static void shape_run(stereo_dsp *d, float *a, unsigned frames, float *dry, attack_guard *guard) {
    stereo_history *h = &d->history;
    int step = 2 * (d->feed.rate / 44100); /* whole room frames at every source rate */
    for (; frames && ramp_on(&h->dynamics); --frames, a += 2) {
        float amount = advance(&h->dynamics);
        if (!amount) {
            h->peak = h->body = h->hit = h->wide = h->wait = 0;
            if (guard) guard->high = guard->hold = 0;
            break;
        }
        a[0] = sample(a[0]);
        a[1] = sample(a[1]);
        float threshold = guard ? attack_frame(guard, a, step, d->follow, 1) : 0;
        float lift = dynamics_lift(d, peak(a[0], a[1]), amount);
        if (guard) lift = attack_lift(d, guard, step, threshold, lift);
        if (ramp_on(&h->smart)) {
            /* Both width modes run during a switch between them. */
            if (ramp_on(&d->width)) widen(a, 1 - advance(&d->width), advance(&d->cross));
            smart_frame(d, a, dry);
            if (dry) ++dry;
            if (lift) {
                float gain = shared_gain(h, lift, peak(a[0], a[1]));
                a[0] *= gain;
                a[1] *= gain;
            }
        } else {
            a[0] *= 1 + lift;
            a[1] *= 1 + lift;
            if (ramp_on(&d->width)) widen(a, 1 - advance(&d->width), advance(&d->cross));
        }
    }
    if (guard)
        for (float *p = a; p < a + 2 * frames; p += 2) attack_frame(guard, p, step, 0, 0);
    if (ramp_on(&d->width)) width_run(d, a, frames);
    if (ramp_on(&h->smart)) smart_run(d, a, frames, dry);
}

/* The dry bridge between rooms can be much louder than either room.
 * Fade both ears together, including the delayed samples from the limiter.
 * If the listener switches off mid-fade, release from the current gain. */
static void room_dip(stereo_dsp *d, float *a, unsigned frames, int room) {
    if (!room) d->hold = 0;
    int fade = d->feed.rate / 50;
    float scale = 1.f / fade;
    for (; frames && (d->hold || d->dip); --frames, a += 2) {
        if (d->hold) {
            --d->hold;
            if (d->dip < fade) ++d->dip;
        } else
            --d->dip;
        float x = 1 - d->dip * scale;
        float gain = .16f + .84f * x * x * x;
        a[0] *= gain;
        a[1] *= gain;
    }
}

/* A slide from or to bypass can straddle a read. Only the final effect on
 * each frame applies the linked gain, after both paths of a switch have met. */
static void output(stereo_dsp *d, float *a, unsigned frames, int level, float *dry) {
    float *start = a;
    stereo_ramp *r = &d->history.smart;
    stereo_output out = { dry, r->choice, r->choice ? 0 : r->left, d->cut };
    int room = level == FEED_SURROUND;
    attack_guard *guard = d->room || (room && !d->unavailable) ? room_begin(d, room) : 0;
    int fade = d->started ? d->feed.rate / 50 : 0;
    if (guard && !guard->fade) guard->mix = 1;
    width_focus *lead = &d->history.focus;
    int focus = r->choice && guard && d->selection != ROOM_CLASSIC;
    float shelf = r->choice ? 1 : 0;
    /* On the way out all three bands share a target. Smart Width can
     * change again before they reach it, even outside DSE Pro. */
    if (focus != lead->trim.choice || (!focus && lead->left && lead->low.to != shelf)) {
        if (focus) {
            if (!focused(lead)) {
                *lead = (width_focus){ 0 };
                if (d->started && r->mix) lead->low.to = lead->voice.to = lead->high.to = 1;
            }
            lead->trim.choice = 1;
        } else {
            /* Only restore the full shelf when Smart Width stays on outside
             * DSE Pro. Fading to Off mustn't briefly widen a protected pan. */
            slide(&lead->trim, 0, 0, fade);
            width_slide(&lead->low, lead->left, shelf, fade);
            width_slide(&lead->voice, lead->left, shelf, fade);
            width_slide(&lead->high, lead->left, shelf, fade);
            lead->left = fade;
        }
    }
    shape_run(d, a, frames, dry, guard);
    unsigned n = 0;
    if (d->room) n = surround_run(d, a, frames, level, &out);
    /* Crossfeed plays on until the loader has the room. surround_run then blends the two. */
    if (room) level = d->room || d->unavailable ? 0 : d->feed.to;
    if (n < frames && (level || d->feed.on))
        n += xfeed_run(&d->feed, a + 2 * n, frames - n, level, &out);
    for (a += 2 * n; n < frames; ++n, a += 2) {
        if (!out.smart && out.left <= 1) {
            d->feed.peak = 0;
            break;
        }
        stereo_limit(&d->feed, &out, a, 0, 1, out.left, 1, 0);
    }
    if (d->hold || d->dip) room_dip(d, start, frames, room);
    d->started = 1;
}

void stereo_run(stereo_dsp *d, float *a, unsigned frames, int setting) {
    unsigned id = (unsigned)setting >> ROOM_SHIFT;
    if (id >= ROOM_COUNT || (id && (setting & ((1 << WIDTH_SHIFT) - 1)) != FEED_SURROUND))
        setting = 0;
    d->selection = setting >> ROOM_SHIFT;
    setting &= (1 << ROOM_SHIFT) - 1;
    int level = setting & ((1 << WIDTH_SHIFT) - 1), width = (setting >> WIDTH_SHIFT) & WIDTH_MASK;
    int dynamics = setting >> DYNAMICS_SHIFT;
    if (width > WIDTH_STEPS || level > FEED_SURROUND || (unsigned)dynamics >= DYNAMICS_LEVELS)
        width = level = dynamics = 0;
    int fade = d->started ? d->feed.rate / 50 : 0;
    stereo_history *h = &d->history;
    int percent = width ? width_percent(width - 1) : 100;
    int smart = (setting & WIDTH_SMART) && percent > 100 ? width : 0;
    if (smart) width = 0;
    int room = level == FEED_SURROUND;
    if (!d->started) d->hold = d->dip = 0;
    if (!room && d->request) room_cancel(d);
    float extra = smart ? (percent - 100) * .01f : 0;
    /* DSE X measures coherence and attacks before routing to the two pairs.
     * Let any previous controls slide out instead of applying them twice. */
    if (frames && (d->room || (room && !d->unavailable)) &&
        room_controls(d, room, extra, .2f * dynamics)) {
        smart = dynamics = 0;
        extra = 0;
    }
    if (dynamics != h->dynamics.choice) {
        /* Turned on mid-song. From rest, what already plays would count as a hit and be lifted, so
         * let the envelopes fall to it from full scale. */
        if (fade && !ramp_on(&h->dynamics)) h->peak = h->body = 1;
        slide(&h->dynamics, dynamics, 0.2f * dynamics, fade);
    }

    if (width != d->width.choice) {
        int w = width ? percent : 100;
        float mix = (100 - w) / (2.0f * (w > 100 ? w : 100));
        slide(&d->width, width, __builtin_fabsf(mix), fade);
        slide(&d->cross, width, mix, fade);
    }
    if (smart != h->smart.choice) slide(&h->smart, smart, extra, fade);
    if (!d->started) d->feed.peak = 0; /* seek, including when Crossfeed was off */
    /* Even 105% adds 0.05. Below 0.04, keep the original peaks for the part
     * of the slide that can still pass an overload through from the input. */
    while (frames && h->smart.left && (!smart || h->smart.mix < 0.04f)) {
        enum { BLOCK = 512 };
        float dry[BLOCK];
        unsigned n = h->smart.left;
        if (n > frames) n = frames;
        if (n > BLOCK) n = BLOCK;
        memset(dry, 0, sizeof *dry * n);
        output(d, a, n, level, dry);
        a += 2 * n;
        frames -= n;
    }
    if (frames) output(d, a, frames, level, 0);
}
