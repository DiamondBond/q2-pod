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
static void dynamics_run(stereo_dsp *d, float *a, unsigned frames) {
    stereo_history *h = &d->history;
    for (float *end = a + 2 * frames; a < end; a += 2) {
        float l = sample(a[0]), r = sample(a[1]), top = peak(l, r);
        float amount = advance(&h->dynamics);
        if (!amount) {
            h->peak = h->body = h->hit = h->wait = 0;
            break;
        }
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
        if (h->peak <= edge)
            h->hit = 0;
        else {
            if (h->peak > h->hit) h->hit = h->peak;
            float lift = amount;
            if (h->peak < 2 * edge) lift *= 2 * (h->peak - edge) / h->peak;
            if (lift > 1 - h->hit) lift = 1 - h->hit;
            l *= 1 + lift;
            r *= 1 + lift;
        }
        a[0] = l;
        a[1] = r;
    }
}

/* The extra side for a second-order shelf. Two trapezoidal integrators keep the
 * low corner accurate even at 384 kHz. At full width the numerator is
 * 1.5 s^2 + sqrt(3) s + 1 over s^2 + sqrt(2) s + 1. Blend in just the difference. */
static inline float extra_side(stereo_dsp *d, float side) {
    stereo_history *h = &d->history;
    float g = d->shelf;
    float high = (side - h->bass - (1.41421356f + g) * h->band) * d->norm;
    float band = h->band + g * high;
    h->band = sample(band + g * high);
    h->bass = sample(h->bass + 2 * g * band);
    return high + 0.63567449f * band; /* 2 * (sqrt(3) - sqrt(2)) */
}

/* Filter only the extra side signal. Equal and opposite corrections preserve the
 * centre, so the headphone effect after this answers a centred voice as it does at 100%.
 * One gain for both ears catches what no longer fits below full scale, so a loud song is
 * widened as much as a quiet one. A headphone effect does that itself once it has faded in.
 * A cut here too would turn the voice down for peaks that still fit after it. */
static void smart_run(stereo_dsp *d, float *a, unsigned frames) {
    stereo_history *h = &d->history;
    for (float *end = a + 2 * frames; a < end; a += 2) {
        /* Settled: keep the filter in registers. One range check on the result also catches a bad
         * sample before it reaches the state. The careful frame below handles that one. */
        if (!h->smart.left && h->smart.mix && !h->fade) {
            const float amount = h->smart.mix, g = d->shelf, norm = d->norm,
                        release = d->feed.release;
            float bass = h->bass, band = h->band, over = h->over;
            /* Stop every 128 frames, so sample() below drops a decaying tail before denormals. */
            float *stop = end - a > 2 * 128 ? a + 2 * 128 : end;
            for (; a < stop; a += 2) {
                float l = a[0], r = a[1];
                float high = (0.5f * (l - r) - bass - (1.41421356f + g) * band) * norm;
                float mid = band + g * high, side = amount * (high + 0.63567449f * mid);
                float left = l + side, right = r - side, top = peak(left, right);
                if (!(top <= 1) || over) {
                    if (!(top < 1e6f)) break;
                    float gain = peak_gain(&over, h->phones ? 0 : top, release, 0);
                    left *= gain, right *= gain;
                }
                band = mid + g * high, bass += 2 * g * mid;
                a[0] = left, a[1] = right;
            }
            h->bass = sample(bass), h->band = sample(band), h->over = over;
            if (a == end) break;
        }
        float amount = advance(&h->smart);
        if (!amount) {
            h->bass = h->band = h->over = 0;
            break;
        }
        float l = sample(a[0]), r = sample(a[1]), side = 0.5f * (l - r);
        side = amount * extra_side(d, side);
        float left = l + side, right = r - side, top = peak(left, right);
        float gain = peak_gain(&h->over, h->phones && !h->fade ? 0 : top, d->feed.release, 0);
        if (h->fade) --h->fade;
        /* 105% adds 0.05. Below that, ease out any cut left from an earlier peak or
         * already needed by the input. Always catch the overload widening itself adds. */
        if (amount < 0.04f && gain < 1) {
            gain = 1 + (gain - 1) * (25 * amount);
            float limit = peak(l, r);
            if (limit < 1) limit = 1;
            if (top * gain > limit) gain = (1 - 0x1p-23f) * limit / top;
        }
        a[0] = left * gain;
        a[1] = right * gain;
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
        float mix = (100 - w) / (2.0f * (w > 100 ? w : 100));
        slide(&d->width, width, __builtin_fabsf(mix), fade);
        slide(&d->cross, width, mix, fade);
    }
    if (smart != h->smart.choice)
        slide(&h->smart, smart, smart ? (percent - 100) * 0.01f : 0, fade);
    if (ramp_on(&d->width)) width_run(d, a, frames);
    int room = level == FEED_SURROUND;
    if (!room) d->unavailable = 0;
#ifdef __mips__
    if (room && !d->room && !d->unavailable) d->unavailable = !have_msa();
#endif
    /* Open the room first: Smart Width leaves the peaks to it only if it can run. A room
     * starts a track or seek at full level. Crossfeed slides in. */
    if (room && !d->room && !d->unavailable) surround_run(d, a, 0, level);
    int phones = d->unavailable ? 0 : level;
    if (phones != h->phones || !d->started) {
        h->phones = phones;
        h->fade = !phones ? 0 : room ? fade : d->feed.mix < 1 ? d->feed.rate / 50 : 0;
        /* Take over the cut Crossfeed is holding, so a loud song is not cut twice. */
        if ((!phones || h->fade) && ramp_on(&h->smart) && d->feed.peak > h->over)
            h->over = d->feed.peak, d->feed.peak = 0;
    }
    if (ramp_on(&h->smart))
        smart_run(d, a, frames);
    else
        h->fade = h->fade > (int)frames ? h->fade - (int)frames : 0;
    if (d->room || (room && !d->unavailable))
        surround_run(d, a, frames, level);
    else if ((!room && level) || d->feed.on)
        xfeed_run(&d->feed, a, frames, room ? 0 : level);
    d->started = 1;
}
