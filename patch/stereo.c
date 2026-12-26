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
    d->low = 12000.0f / rate;
    d->narrow = 200.0f / rate; /* 5 ms */
    d->widen = 6.25f / rate;   /* 160 ms */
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

static inline float unit(float x) { return x > 1 ? 1 : x > 0 ? x : 0; }

/* An EQ tail that is safe to play can underflow when squared on MIPS.
 * Ignore it in the detector only, well below the silence threshold. */
static inline float dse_sample(float x) {
    float v = __builtin_fabsf(x);
    return v > 1e-8f && v < 1e6f ? x : 0;
}

/* A delayed copy also has side power. Look for an almost perfect match
 * within 1 ms, including halfway between samples. The factor of two in
 * the interpolated value cancels in the squared correlation.
 * ponytail: a longer probe could catch larger delays, at more cost per update. */
static int delayed(const float *l, const float *r, int n) {
    int step = n > 24 ? 2 : 1;
    for (int lag = 1; lag <= n; ++lag) {
        float ll = 0, rr = 0, lr = 0, lh = 0, hh = 0;
        for (int i = 0; i < n; i += step) {
            float x = l[i], y = r[i + lag], half = y + r[i + lag - 1];
            ll += x * x;
            rr += y * y;
            lr += x * y;
            lh += x * half;
            hh += half * half;
        }
        if ((double)lr * lr > 0.993 * ll * rr || (double)lh * lh > 0.993 * ll * hh) return 1;
    }
    return 0;
}

static float average(float old, float sum) {
    float next = old + 0.25f * (sum - old);
    return __builtin_fabsf(next) > 1e-16f ? next : 0; /* drop a decaying tail before denormals */
}

static float width_room(float mid, float side) {
    return unit(2 * (mid - side) / (mid + side) - 0.25f);
}

/* Diamond Sound Engine (DSE). Every 5 ms update the same moving average for all
 * five measurements. The determinant of the input covariance vanishes for a single
 * pan, including opposite polarity. Separately leave already wide signals alone,
 * both in the recording and at the ears. */
static void dse_update(dse_width *w) {
    dse_power *p = &w->mean, *s = &w->sum;
    p->mid = average(p->mid, s->mid);
    p->side = average(p->side, s->side);
    p->cross = average(p->cross, s->cross);
    p->ear_mid = average(p->ear_mid, s->ear_mid);
    p->ear_side = average(p->ear_side, s->ear_side);
    float in = p->mid + p->side, out = p->ear_mid + p->ear_side;
    float floor = 1e-10f * w->frames;
    w->attack = 16 * in / w->frames;
    w->target = 0;
    if (w->hold) --w->hold;
    if (in > floor && out > floor && s->side > floor) {
        float spread = 4 * (p->mid * p->side - p->cross * p->cross) / (in * in);
        float source = unit(3 * spread - 0.05f) * width_room(p->mid, p->side);
        float target = source * width_room(p->ear_mid, p->ear_side);
        int n = w->count / 2;
        if (target &&
            (delayed(w->probe[0], w->probe[1], n) || delayed(w->probe[1], w->probe[0], n)))
            w->hold = 4; /* 20 ms across brief losses of the match */
        if (!w->hold) w->target = target;
    }
    *s = (dse_power){ 0 };
    w->frames = w->count = w->skip = 0;
}

/* Measure the original stereo pair alongside its render. Suppress an onset
 * immediately, close in 5 ms and reopen in 160 ms, independently of slider changes. */
static inline float dse_gain(stereo_dsp *d, const float *source, float mid, float side) {
    dse_width *w = &d->history.dse;
    float l = dse_sample(source[0]), r = dse_sample(source[1]);
    float m = 0.5f * (l + r), s = 0.5f * (l - r);
    mid = dse_sample(mid);
    side = dse_sample(side);
    w->sum.mid += m * m;
    w->sum.side += s * s;
    w->sum.cross += m * s;
    w->sum.ear_mid += mid * mid;
    w->sum.ear_side += side * side;
    int rate = d->feed.rate;
    if (rate > DSE_RATE) {
        l = w->low_l = dse_sample(w->low_l + d->low * (l - w->low_l));
        r = w->low_r = dse_sample(w->low_r + d->low * (r - w->low_r));
        l = w->low2_l = dse_sample(w->low2_l + d->low * (l - w->low2_l));
        r = w->low2_r = dse_sample(w->low2_r + d->low * (r - w->low2_r));
    }
    /* A stride of ceil(rate / DSE_RATE) bounds the number of samples kept. */
    if (w->frames >= rate / 200 - rate / 500 && !w->skip--) {
        w->probe[0][w->count] = l;
        w->probe[1][w->count++] = r;
        w->skip = (rate - 1) / DSE_RATE;
    }
    if (m * m + s * s > w->attack) {
        w->target = w->gain = 0;
        w->hold = 4;
    }
    if (++w->frames >= rate / 200) dse_update(w);
    w->gain += (w->target - w->gain) * (w->target < w->gain ? d->narrow : d->widen);
    if (w->gain < 1e-7f) w->gain = 0;
    return w->gain;
}

/* Add only what fits at both ears. Giving up some width first keeps a peak
 * from turning down a simultaneous centre note. Keep the linked limiter last. */
static float correction(stereo_dsp *d, const float *source, float l, float r, float add) {
    float width = dse_gain(d, source, 0.5f * (l + r), 0.5f * (l - r));
    float side = width * add;
    if (peak(l + side, r - side) > 1 && side) {
        float edge = l > -r ? l : -r;
        if (side < 0) edge = r > -l ? r : -l;
        float room = edge < 1 ? 1 - edge : 0;
        if (room < __builtin_fabsf(side)) {
            side = side > 0 ? room : -room;
            d->history.dse.gain = side / add;
        }
    }
    return side;
}

void smart_run(stereo_dsp *d, float *a, unsigned frames, const float *source) {
    stereo_history *h = &d->history;
    for (float *end = a + 2 * frames; a < end; a += 2, source += 2) {
        /* Keep the settled filter in registers. Reject invalid inputs before updating
         * the detector so the careful frame below measures them only once. */
        if (!h->smart.left && h->smart.mix) {
            const float amount = h->smart.mix, g = d->shelf, norm = d->norm,
                        release = d->feed.release;
            float bass = h->bass, band = h->band, over = h->over;
            /* Stop every 128 frames, so sample() below drops a decaying tail before denormals. */
            float *stop = end - a > 2 * 128 ? a + 2 * 128 : end;
            for (; a < stop; a += 2, source += 2) {
                float l = a[0], r = a[1];
                if (!(__builtin_fabsf(l) < 1e6f && __builtin_fabsf(r) < 1e6f)) break;
                float high = (0.5f * (l - r) - bass - (1.41421356f + g) * band) * norm;
                float mid = band + g * high;
                float side = correction(d, source, l, r, amount * (high + 0.63567449f * mid));
                float left = l + side, right = r - side, top = peak(left, right);
                if (top > 1 || over) {
                    float gain = peak_gain(&over, top, release, 0);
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
            h->dse = (dse_width){ 0 };
            break;
        }
        float l = sample(a[0]), r = sample(a[1]), side = 0.5f * (l - r);
        side = correction(d, source, l, r, amount * extra_side(d, side));
        float left = l + side, right = r - side, top = peak(left, right);
        float gain = peak_gain(&h->over, top, d->feed.release, 0);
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

/* Crossfeed overwrites its input. Keep a short copy only when both effects
 * are running. Surround already keeps the source samples in its own buffers. */
void stereo_feed(stereo_dsp *d, float *a, unsigned frames, int level) {
    if (!level && !d->feed.on) {
        if (ramp_on(&d->history.smart)) smart_run(d, a, frames, a);
        return;
    }
    while (frames && ramp_on(&d->history.smart)) {
        float source[2 * 128];
        unsigned n = frames > 128 ? 128 : frames;
        memcpy(source, a, 2 * n * sizeof(float));
        xfeed_run(&d->feed, a, n, level);
        smart_run(d, a, n, source);
        a += 2 * n;
        frames -= n;
    }
    if (frames) xfeed_run(&d->feed, a, frames, level);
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
    if (d->room || (room && !d->unavailable))
        surround_run(d, a, frames, level);
    else
        stereo_feed(d, a, frames, room ? 0 : level);
    d->started = 1;
}
