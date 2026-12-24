/* The stereo stage in hciplayer, after EQ, Mono Audio and Swap L/R. */
#include "peq.h"

void stereo_reset(stereo_dsp *d, int rate) {
    *d = (stereo_dsp){ 0 };
    xfeed_reset(&d->feed, rate);
    if (!d->feed.rate) return;
    /* Bilinear one-poles, k / (1 + k) with k = tan(pi * Hz / rate).
     * At 150 Hz the small-angle approximation suffices even at 8 kHz. */
    const float pi = 3.14159265f;
    d->low = (pi * 150) / (rate + pi * 150);
    if (rate > 48000) {
        float w = (pi * 20000) / rate, s = sinf(w);
        d->high = s / (s + cosf(w));
    }
    d->release = 1 - 20.0f / rate; /* 50 ms */
    d->follow = 40.0f / rate;      /* 25 ms */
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
    if (r->left) r->mix = --r->left ? r->mix + r->step : r->to;
    return r->mix;
}

static inline void widen(float *a, float mix) {
    float l = a[0], r = a[1], own = 1 - __builtin_fabsf(mix);
    if (!__builtin_isfinite(l)) l = 0;
    if (!__builtin_isfinite(r)) r = 0;
    a[0] = own * l + mix * r;
    a[1] = own * r + mix * l;
}

/* Scale the side (L-R) relative to the centre (L+R). Above 100%, attenuate the centre
 * instead of boosting the sides. The absolute weights sum to one, so a full-scale pair
 * can't overload the next stage. The wheel and preset changes slide over 20 ms. */
static void width_run(stereo_ramp *r, float *a, unsigned frames) {
    for (; frames && r->left; --frames, a += 2) widen(a, advance(r));
    if (!r->mix) return;
    float mix = r->mix;
    for (float *end = a + 2 * frames; a < end; a += 2) widen(a, mix);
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

/* Follow a hit at once. Once its body catches up the lift vanishes, even on a loud
 * sustained note. One gain for both ears, at most 20% or 40%. Above half scale taper
 * that lift to zero at full scale, so even the loudest sample fits without clipping. */
static void dynamics_run(stereo_dsp *d, float *a, unsigned frames) {
    stereo_history *h = &d->history;
    for (float *end = a + 2 * frames; a < end; a += 2) {
        float l = sample(a[0]), r = sample(a[1]), top = peak(l, r);
        float amount = advance(&h->dynamics);
        if (!amount) {
            h->peak = h->body = 0;
            break;
        }
        if (top < 0.001f) top = 0.001f; /* don't lift a noise floor */
        h->peak *= d->release;
        if (top > h->peak) h->peak = top;
        h->body += (h->peak - h->body) * d->follow;
        if (h->body < 0.001f) h->body = 0.001f;
        float rise = h->peak - 1.25f * h->body;
        if (rise > 0 && h->peak < 1) {
            float lift = amount * (rise / h->peak);
            if (h->peak > 0.5f) lift *= 2 * (1 - h->peak);
            l *= 1 + lift;
            r *= 1 + lift;
        }
        a[0] = l;
        a[1] = r;
    }
}

static inline float lowpass(float x, float *z, float k) {
    float step = k * (x - *z), y = *z + step, next = *z + 2 * step;
    *z = __builtin_fabsf(next) > 1e-20f ? next : 0; /* no denormal tails */
    return y;
}

/* Filter only the extra side signal. Equal and opposite corrections preserve the
 * centre. If a peak leaves too little room, reduce the addition at once and let
 * it recover slowly. Never turn down the original pair, even above full scale. */
static void smart_run(stereo_dsp *d, float *a, unsigned frames) {
    stereo_history *h = &d->history;
    for (float *end = a + 2 * frames; a < end; a += 2) {
        float amount = advance(&h->smart);
        if (!amount) {
            h->bass = h->treble = h->cut = 0;
            break;
        }
        float l = sample(a[0]), r = sample(a[1]), side = 0.5f * (l - r);
        side -= lowpass(side, &h->bass, d->low);
        if (d->high) side = lowpass(side, &h->treble, d->high);
        float add = side * amount, room = 1 - peak(l, r);
        if (room < 0) room = 0;
        h->cut = h->cut > 1e-7f ? h->cut * d->release : 0;
        if (__builtin_fabsf(add) * (1 - h->cut) > room) {
            h->cut = 1 - room / __builtin_fabsf(add);
            add = __builtin_copysignf(room, add);
        } else
            add *= 1 - h->cut;
        a[0] = l + add;
        a[1] = r - add;
    }
}

void stereo_run(stereo_dsp *d, float *a, unsigned frames, int setting) {
    int level = setting & ((1 << WIDTH_SHIFT) - 1), width = (setting >> WIDTH_SHIFT) & WIDTH_MASK;
    int dynamics = setting >> DYNAMICS_SHIFT;
    if (width > WIDTH_STEPS || level > FEED_SURROUND || (unsigned)dynamics >= DYNAMICS_LEVELS)
        width = level = dynamics = 0;
    int fade = d->started ? d->feed.rate / 50 : 0;
    stereo_history *h = &d->history;
    if (dynamics != h->dynamics.choice) slide(&h->dynamics, dynamics, 0.2f * dynamics, fade);
    if (ramp_on(&h->dynamics)) dynamics_run(d, a, frames);

    int percent = width ? width_percent(width - 1) : 100;
    int smart = (setting & WIDTH_SMART) && percent > 100 ? width : 0;
    if (smart) width = 0;
    if (width != d->width.choice) {
        int w = width ? percent : 100;
        slide(&d->width, width, (100 - w) / (2.0f * (w > 100 ? w : 100)), fade);
    }
    if (smart != h->smart.choice)
        slide(&h->smart, smart, smart ? (percent - 100) * 0.01f : 0, fade);
    /* On a mode change, let the old stage reach unity before the new one starts.
     * The switch can fall anywhere within a decoder block. */
    unsigned wait = smart ? d->width.left : h->smart.left;
    if (wait > frames) wait = frames;
    if (ramp_on(&d->width)) {
        unsigned skip = smart ? 0 : wait;
        width_run(&d->width, a + 2 * skip, frames - skip);
    }
    int room = level == FEED_SURROUND;
    if (!room) d->unavailable = 0;
#ifdef __mips__
    if (room && !d->room && !d->unavailable) d->unavailable = !have_msa();
#endif
    if (d->room || (room && !d->unavailable))
        surround_run(d, a, frames, level);
    else if ((!room && level) || d->feed.on)
        xfeed_run(&d->feed, a, frames, room ? 0 : level);
    if (ramp_on(&h->smart)) {
        unsigned skip = smart ? wait : 0;
        smart_run(d, a + 2 * skip, frames - skip);
    }
    d->started = 1;
}
