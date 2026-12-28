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

/* Modified to add the DSE Studio analysis and routing. */
/* DSE X, included by surround.c to share its packed stereo FFT.
 * Separate the front and surrounding speakers before either room response.
 * Four overlapping sine windows have unit summed square. One pair of hops
 * fills an early partition, giving a fixed delay even on single-frame reads. */
enum {
    WINDOW = 2 * EARLY,
    HOP = WINDOW / 4,
    FREQ = WINDOW / 2 + 1,
    PRE = WINDOW - HOP,
    SPATIAL_DELAY = PRE + EARLY,
    DIRECT = 20
};

typedef struct {
    float l, r, re, im;
} covariance;
typedef struct {
    covariance band, line;
    float energy, mid, side, width, rise, send_mid, send_side, detail;
} spatial_bin;
/* DSE X adaptive reflection send. A short-time power history describes the
 * mix in relative units. Turning the recording down leaves these ratios
 * unchanged, apart from a guard for digital silence. */
enum { BANDS = 12, HISTORY = 75 };
typedef struct {
    float block[HISTORY], peak[HISTORY];
    float band[BANDS], level[BANDS], root[BANDS];
    float mid, side, recent, baseline, room, cap;
    unsigned pos, frames;
    float body, upper, high, hold, dense, return_gain, return_target[2];
    unsigned step, tick;
    float arc, lag;
} scene_state;

typedef struct {
    scene_state scene;
    unsigned skip;
    float signal[2 * (DIRECT + PRE + EARLY)];
    float overlap[4][2 * PRE], side[2 * BLOCK], late[2 * BLOCK], ready[2 * EARLY];
    float change[2 * BLOCK], lateral[2 * BLOCK];
    spatial_bin bin[FREQ];
    float floor[3], impact;
    float wet_early[2 * EARLY], wet_late[2 * BLOCK];
} spatial_stream;
typedef struct spatial {
    /* The change in the front shares its coefficients with the direct path.
     * Separate histories let the output protection restore the whole front. */
    bank room, early, change_room, change_early, lateral;
    pair pending[BINS], change[SHORT_BINS], lateral_bins[SHORT_BINS];
    float left[WINDOW], right[WINDOW];
    unsigned direct, bass, body, top, lag_frames, edges[BANDS + 1];
    float hop_seconds;
    float window[WINDOW], taper[FREQ];
    unsigned short lo[FREQ], hi[FREQ];
    float width, dynamics;
    double power[FREQ + 1][4];
    covariance line[FREQ];
    four gain[FREQ], angle[FREQ];
    spatial_stream stream;
} spatial;

/* The files store full-precision 48 kHz taps. On the loader thread convert
 * all four paths together, centring frame 20 on frame 19. As in the offline
 * conversion, the polyphase filter is a 3201-tap Kaiser-windowed sinc, beta
 * 12, cut at the new Nyquist. Its half lives in unused history during load. */
enum { UP = 147, DOWN = 160, LOBE = 10 * DOWN };
static void spatial_kernel(float *h) {
    double sum = 0;
    for (int i = 0; i <= LOBE; ++i) {
        double t = (double)i / LOBE, z = 36 * (1 - t * t);
        double term = 1, win = 1;
        for (int j = 1; j <= 24; ++j) {
            term *= z / (j * j);
            win += term;
        }
        double a = 3.141592653589793 * i / DOWN;
        double v = i ? win * sin(a) / a : win;
        sum += i ? 2 * v : v;
        h[i] = (float)v;
    }
    for (int i = 0; i <= LOBE; ++i) h[i] *= (float)(UP / sum);
}

static void spatial_convert(const float *in, const float *kernel, float *out, unsigned at,
                            unsigned count, unsigned frames) {
    for (unsigned i = 0; i < count; ++i) {
        int centre = ((int)(at + i) - 19) * DOWN + DIRECT * UP;
        int j = (centre + UP - 1 - LOBE) / UP;
        if (j < 0) j = 0;
        four v = { 0 };
        for (int p = centre - j * UP; p >= -LOBE && (unsigned)j < frames; p -= UP, ++j)
            v += LOAD(in + 4 * j) * kernel[p < 0 ? -p : p];
        STORE(out + 4 * i, v);
    }
}

static float unit(float x) { return x > 0 ? (x < 1 ? x : 1) : 0; }
static float raised(float x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    return .5 - .5 * cos(3.141592653589793 * x);
}

static void spatial_prepare(spatial *x, unsigned rate) {
    static const unsigned hz[BANDS + 1] = { 188,  281,  398,  563,  797,  1125, 1594,
                                            2250, 3188, 4500, 6375, 9000, 12000 };
    for (unsigned j = 0; j <= BANDS; ++j) x->edges[j] = (hz[j] * WINDOW + rate / 2) / rate;
    x->direct = direct_frame(rate);
    x->lag_frames = rate / 200;
    x->hop_seconds = (float)HOP / rate;
    x->bass = 240 * WINDOW / rate;
    x->body = 1100 * WINDOW / rate;
    x->top = 8000 * WINDOW / rate;
    for (unsigned i = 0; i < WINDOW; ++i)
        x->window[i] = .7071067811865475 * sin((i + .5) * 3.141592653589793 / WINDOW);
    for (unsigned k = 0; k < FREQ; ++k) {
        unsigned radius = (1400 + 47 * k) / 1000;
        x->lo[k] = (unsigned short)(k > radius ? k - radius : 0);
        x->hi[k] = (unsigned short)(k + radius + 1 > FREQ ? FREQ : k + radius + 1);
        float f = (float)(k * rate) / WINDOW;
        x->taper[k] = raised((f - 190) / 265) * raised((17800 - f) / 5600);
    }
    x->stream.skip = PRE / HOP;
}

/* A fade can reach the MIPS FPU's subnormal range when squared or
 * multiplied by a nearly zero FFT coefficient. Flush below -300 dBFS
 * before windowing and again on the inputs to the power detectors. */
static const float spatial_floor = 1e-15f;
static inline float analysis_sample(float v) {
    return __builtin_fabsf(v) < spatial_floor ? 0 : v;
}
static inline four spatial_flush(four v, float minimum) {
    return (four)((words)v & ((v >= minimum) | (v <= -minimum)));
}

/* One-sided cross-power in frequency order. The upper two lanes are
 * conjugates. Wide prefix sums keep a large bass hit from erasing quiet
 * high-frequency detail in the difference between two sums. */
static void spatial_power(spatial *x, const pair *spectrum) {
    for (unsigned k = 0; k < FREQ; ++k) {
        unsigned i = k % HOP, lane = k / HOP;
        int flip = i > HOP / 2;
        if (flip) i = HOP - i, lane = 3 - lane;
        const pair *p = spectrum + i;
        float a = analysis_sample(p->l.re[lane]), b = analysis_sample(p->l.im[lane]);
        float c = analysis_sample(p->r.re[lane]), d = analysis_sample(p->r.im[lane]);
        covariance v = { a * a + b * b, c * c + d * d, a * c + b * d,
                         flip ? a * d - b * c : b * c - a * d };
        x->line[k] = v;
        double *sum = x->power[k], *next = x->power[k + 1];
        next[0] = sum[0] + v.l;
        next[1] = sum[1] + v.r;
        next[2] = sum[2] + v.re;
        next[3] = sum[3] + v.im;
    }
}

/* Look for a simultaneous rise in two of the kick, body and attack bands.
 * Use the second strongest rise as a shared ceiling. Local onset evidence
 * limits the lift in each band equally in both ears and on both sends. */
static void spatial_impact(spatial *x) {
    spatial_stream *s = &x->stream;
    unsigned edge[] = { 1, x->bass + 1, x->body + 1, x->top + 1 };
    float top = 0, second = 0;
    double *end = x->power[edge[3]];
    float floor = .001f * (end[0] + end[1]) + 1e-10f;
    for (unsigned j = 0; j < 3; ++j) {
        double *a = x->power[edge[j]], *b = x->power[edge[j + 1]];
        float e = b[0] - a[0] + (b[1] - a[1]);
        float rise = unit((e - 1.65f * s->floor[j]) / (.84f * e + floor));
        s->floor[j] += .17f * (e - s->floor[j]);
        if (s->floor[j] < 1e-18f) s->floor[j] = 0;
        if (rise > top)
            second = top, top = rise;
        else if (rise > second)
            second = rise;
    }
    s->impact *= .70f;
    if (second > s->impact) s->impact = second;
    if (s->impact < 1e-5f) s->impact = 0;
}

/* Each component can decay alone. Keep its square in the normal float
 * range when computing coherence, even with one channel still playing. */
static inline float follow_component(float old, float sample) {
    float v = .73f * old + .27f * sample;
    return __builtin_fabsf(v) < 1e-18f ? 0 : v;
}

static inline void follow_power(covariance *v, covariance a) {
    v->l = follow_component(v->l, a.l);
    v->r = follow_component(v->r, a.r);
    v->re = follow_component(v->re, a.re);
    v->im = follow_component(v->im, a.im);
}

static inline float coherence(const covariance *v, float geo) {
    return unit(__builtin_sqrtf(v->re * v->re + v->im * v->im) / (geo + 4e-24f));
}

/* Normalised determinant of either L/R or M/S covariance. A single
 * source, including a coherent pan, has rank one. Check each line as
 * well as its neighbours so phase winding cannot masquerade as a room. */
static inline float spread(const covariance *v) {
    /* Near silence the determinant of a coherent pair can underflow
     * even while both diagonal terms are normal. */
    float product = v->l * v->r;
    if (product < 1e-22f) return 0;
    float sum = v->l + v->r + 1e-15f;
    float ratio = unit(4 * (product - v->re * v->re - v->im * v->im) / (sum * sum));
    /* Even with the other spread at one, the geometric mean cannot
     * open Zenith below this point. Drop it before multiplying. */
    return ratio < .045f * .045f ? 0 : ratio;
}

static inline float smooth_level(float y) {
    y = unit(y);
    return y * y * (3 - 2 * y);
}

static inline float track_power(float old, float x, float a) {
    float y = old + a * (x - old);
    return y > 1e-18f ? y : 0;
}

/* The centre of the current analysis window leads the corresponding
 * output hop by 512 samples. That is enough time to fade the previous
 * return down before an incoming crash reaches the front. */
static float spectral_energy(const spatial *x, unsigned first) {
    const double *a = x->power[x->edges[first]], *b = x->power[x->edges[BANDS]];
    return (b[0] - a[0] + (b[1] - a[1])) / (WINDOW * WINDOW);
}

static int protect_transition(spatial *x, float block, float peak, float busy, float wide) {
    scene_state *s = &x->stream.scene;
    float power = spectral_energy(x, 0), upper = spectral_energy(x, 6);
    float high = spectral_energy(x, 8);
    float ref = s->baseline + 1e-15f;
    /* Fast spectral change and simultaneous broadband energy. A small
     * isolated cymbal can be very bright without being a loud entrance. */
    int bright = upper > 2.8f * (s->upper + .008f * ref) && high > 2.6f * (s->high + .004f * ref);
    int rise = power > 1.48f * s->body;
    int crash = bright && rise && upper > .12f * ref && high > .032f * ref && power > .62f * ref &&
                (peak > 6.f * ref || block > 1.18f * ref);
    int surge = block > 2.4f * ref && peak > 12.f * ref && power > 1.9f * s->body &&
                upper > .10f * ref && (busy > .45f || s->dense > .47f || high > .043f * ref);
    float a = s->frames == 1 ? 1.f : .043f;
    s->body = track_power(s->body, power, a);
    s->upper = track_power(s->upper, upper, a);
    s->high = track_power(s->high, high, a);
    s->dense = track_power(s->dense, busy, .13f);
    float hold = s->hold - x->hop_seconds;
    /* A short hit is protected at its attack. Extend protection only
     * if it lands in a busy passage, or the music stays elevated. */
    if ((crash || surge) && s->frames > 10) {
        float time = (s->dense > .46f || busy > .66f) ? .255f : .074f;
        if (hold < time) hold = time;
    }
    if (hold < .190f &&
        ((busy > .865f && s->dense > .60f) || (wide > .91f && s->dense > .64f) ||
         (hold > 0 && (s->dense > .735f || (s->recent > 1.41f * ref && s->dense > .51f))))) {
        hold = .190f;
    }
    s->hold = hold > 0 ? hold : 0;
    int closed = s->hold > 0;
    s->return_target[s->step] = closed ? 0 : 1;
    s->step ^= 1;
    return closed;
}

/* A single source with interchannel delay may look like diffuse sound.
 * Check normalised correlation at either sign of delay up to 5 ms.
 * Difference the samples for this test only. Never shift the music. */
static float delayed_copy(spatial *x, const float *input) {
    int lag = x->lag_frames;
    float *first = x->left, *second = x->right;
    for (int i = 1; i < WINDOW; ++i) {
        first[i] = analysis_sample(input[2 * i] - .90f * input[2 * i - 2]);
        second[i] = analysis_sample(input[2 * i + 1] - .90f * input[2 * i - 1]);
    }
    float left = 0, maximum = 0;
    for (int i = lag + 1; i < WINDOW - lag; i += 4) left += first[i] * first[i];
    if (left < 1e-15f) return 1;
    /* Test four delays in parallel without changing the order of any
     * dot product. Start with zero for mono. At 44.1 and 48 kHz a side
     * of the search is exactly 55 or 60 full vectors. */
    for (int k = 0; k <= 2 * lag; k += 4) {
        int d = !k ? 0 : k <= lag ? -k : k - lag - 3;
        four right = { 0 }, product = { 0 };
        for (int i = lag + 1; i < WINDOW - lag; i += 4) {
            four b = LOAD(second + i + d);
            right += b * b;
            product += b * first[i];
        }
        for (int j = 0; j < 4; ++j) {
            /* Even the smallest denominator caps these scores at .64,
             * below the .76 threshold. Avoid both tiny products. */
            float p = product[j];
            if (__builtin_fabsf(p) < 8e-16f) continue;
            float score = p * p / (left * right[j] + 1e-30f);
            if (score > maximum) maximum = score;
        }
        if (maximum >= .98f) break;
    }
    return raised((maximum - .76f) / .22f);
}

/* The fast decision restricts both spatial paths. The quieter reflection
 * send has its own, more conservative opening rule. Neither touches the
 * direct signal, the gain on new attacks or the width control. */
static float room_permission(spatial *x, const float *in) {
    scene_state *s = &x->stream.scene;
    float peak = 0, block = 0;
    /* The middle hop of the current analysis window, two channels. */
    for (unsigned j = WINDOW - HOP; j < WINDOW + HOP; ++j) {
        float v = analysis_sample(in[j]);
        float e = v * v;
        if (e > peak) peak = e;
        block += e;
    }
    block *= 1.f / (2 * HOP);
    s->peak[s->pos] = peak;
    s->block[s->pos] = block;
    s->pos = (s->pos + 1) % HISTORY;
    if (s->frames < HISTORY) ++s->frames;
    float total = 0, highest = 0;
    for (unsigned i = 0; i < s->frames; ++i) {
        total += s->block[i];
        if (s->peak[i] > highest) highest = s->peak[i];
    }
    float crest = highest * s->frames / (total + 1e-17f);
    float sum = 0, roots = 0, persistence = 0, common = 0, difference = 0;
    for (unsigned j = 0; j < BANDS; ++j) {
        double *lo = x->power[x->edges[j]], *hi = x->power[x->edges[j + 1]];
        float power = (hi[0] - lo[0]) + (hi[1] - lo[1]);
        float cross = 2 * (hi[2] - lo[2]);
        common += power + cross;
        difference += power - cross;
        float fast = track_power(s->band[j], power, .085f);
        s->band[j] = fast;
        sum += fast;
        roots += __builtin_sqrtf(fast);
        float speed = s->frames == 1 ? 1.f : .033f;
        s->level[j] = track_power(s->level[j], power, speed);
        s->root[j] = track_power(s->root[j], __builtin_sqrtf(power), speed);
        persistence += unit(s->root[j] * s->root[j] / (s->level[j] + 1e-15f));
    }
    persistence /= BANDS;
    float occupancy = unit(roots * roots / (BANDS * sum + 1e-15f));
    s->mid = track_power(s->mid, common, .073f);
    s->side = track_power(s->side, difference, .073f);
    float stage = unit(s->side / (s->side + s->mid + 1e-15f));
    float steady = smooth_level((persistence - .74f) / .152f);
    float full = smooth_level((occupancy - .46f) / .29f);
    float compressed = 1 - smooth_level((crest - 5.5f) / 8.5f);
    float crowded = full * (.55f + .45f * steady);
    /* A small crest factor by itself can also be a sustained harmony
     * above a sparse backing. Require spectral evidence for a full veto. */
    float solid = compressed * (.21f + .79f * smooth_level((occupancy - .32f) / .23f)) *
                  (.87f + .13f * steady);
    float busy = 1 - (1 - crowded) * (1 - solid);
    float wide = smooth_level((stage - .155f) / .193f);
    float wall =
        smooth_level((persistence - .835f) / .092f) * smooth_level((occupancy - .40f) / .22f);
    if (wall > busy) busy = wall;
    s->recent = track_power(s->recent, block, .15f);
    s->baseline = track_power(s->baseline, block, s->frames == 1 ? 1.f : .012f);
    float jump = smooth_level((s->recent / (s->baseline + 1e-15f) - 1.45f) / 1.6f);
    float hit = smooth_level((x->stream.impact - .36f) / .55f);
    float guard = 1 - (1 - jump) * (1 - .84f * hit);
    /* Smart sets a limit on movement, then checks individual frequencies.
     * A single delay search serves four hops. The limit recovers slowly. */
    if (!(s->tick++ % 4)) s->lag = delayed_copy(x, in);
    float stop = raised((stage - .165f) / .26f);
    if (.82f * busy * busy > stop) stop = .82f * busy * busy;
    if (.83f * guard > stop) stop = .83f * guard;
    if (s->lag > stop) stop = s->lag;
    double *end = x->power[FREQ];
    float want = end[0] + end[1] < 1e-14 || stage < .0005f ? 0 : 1 - stop;
    s->arc += (want < s->arc ? .42f : .035f) * (want - s->arc);
    if (s->arc < .00001f) s->arc = 0;

    int closed = protect_transition(x, block, peak, busy, wide);
    float demand = (1 - busy) * (1 - wide) * (1 - guard);
    demand *= smooth_level(((float)s->frames - 6) / 18);
    if (total < 1e-15f || s->recent < .0025f * s->baseline) demand = 0;
    /* Open gently, close faster than the first reflections arrive. A soft
     * knee at the bottom removes the residual haze of very low settings. */
    s->room = track_power(s->room, demand, demand > s->room ? .071f : .43f);
    if (closed) s->room = 0;
    float open = smooth_level((s->room - .070f) / .78f);
    if (open > 1 - busy) open = 1 - busy;
    if (open > 1 - wide) open = 1 - wide;
    open *= 1 - .64f * guard;
    return open;
}

static void spatial_angles(spatial *x) {
    for (unsigned k = 0; k < FREQ; ++k) {
        spatial_bin *b = &x->stream.bin[k];
        double *a = x->power[x->lo[k]], *z = x->power[x->hi[k]];
        covariance band = { z[0] - a[0], z[1] - a[1], z[2] - a[2], z[3] - a[3] };
        follow_power(&b->band, band);
        follow_power(&b->line, x->line[k]);
        float energy = band.l + band.r;
        float attack = unit((energy - 2.5f * b->energy) / (energy + 4e-24f));
        /* A broadband hit can start over an already steady note. Let the
         * shared lift through where this neighbourhood is also rising. */
        float rise = unit(1.5f * attack);
        b->rise *= .75f;
        if (rise > b->rise) b->rise = rise;
        if (b->rise < 1e-5f) b->rise = 0;
        b->energy = .65f * b->energy + .35f * energy;
        if (b->energy < 1e-22f) b->energy = 0;
        float sum = b->band.l + b->band.r + 4e-24f;
        float geo = __builtin_sqrtf(b->band.l * b->band.r);
        float balance = unit(2 * geo / sum), diffuse = 1 - coherence(&b->band, geo);
        /* The square root below would magnify roundoff on coherent pans. */
        if (diffuse < 5e-7f) diffuse = 0;
        float opposed = unit(-2 * b->band.re / sum);
        float g = balance * x->taper[k] * (1 - .67f * attack);
        float mid = g * .64f * unit(1.68f * diffuse);
        float side = .24f + 1.12f * __builtin_sqrtf(diffuse) + .74f * opposed;
        side = g * (side < 1.19f ? side : 1.19f);
        b->mid += (mid - b->mid) * (mid > b->mid ? .32f : .50f);
        b->side += (side - b->side) * (side > b->side ? .32f : .50f);
        float geom = __builtin_sqrtf(b->line.l * b->line.r);
        float line = coherence(&b->line, geom);
        float eligible = raised((1 - line - .012f) / .092f) * (1 - raised((opposed - .25f) / .55f));
        if (geom < 1e-18f) eligible = 0;
        b->detail += (eligible < b->detail ? .52f : .19f) * (eligible - b->detail);
        if (b->detail < 1e-6f) b->detail = 0;

        /* Zenith sees only decorrelated, off-centre energy. */
        float spread_mix = __builtin_sqrtf(spread(&b->band) * spread(&b->line));
        float centre = unit(2 * b->band.re / sum);
        float space = unit(1.52f * (spread_mix - .045f));
        space = space * space * (3 - 2 * space);
        float direct = unit(1.25f * centre);
        float room = x->taper[k] * (1 - .94f * b->rise) * (1 - .88f * direct * direct);
        float send = room * space;
        float send_mid = .94f * send * (1 - centre);
        float send_side = send * (1 - .84f * opposed);
        b->send_mid += (send_mid - b->send_mid) * (send_mid > b->send_mid ? .24f : .62f);
        b->send_side += (send_side - b->send_side) * (send_side > b->send_side ? .24f : .62f);
        if (b->send_mid < 1e-8f) b->send_mid = 0;
        if (b->send_side < 1e-8f) b->send_side = 0;
        float extra = 0;
        if (x->width) {
            float safe = unit(1.15f - 3 * opposed);
            extra = x->width * g * safe * unit(3 * diffuse - .20f) * unit(3 * (.94f - line));
        }
        b->width += (extra - b->width) * (extra > b->width ? .24f : .60f);
        if (b->mid < 1e-8f) b->mid = 0;
        if (b->side < 1e-8f) b->side = 0;
        if (b->width < 1e-8f) b->width = 0;
    }
}

/* The angles never exceed 1.19 radians. Evaluate both rotations on the four
 * FFT lanes together, without a library call for each frequency. */
static inline vector spatial_rotation(four a) {
    /* At tiny angles sin(a) rounds to a and cos(a) to one. Keep the
     * linear term without computing a subnormal cubic correction. */
    four h = spatial_flush(a, 1e-10f);
    four t = h * h;
    four p = 1.f / 362880 - t * (1.f / 39916800);
    four s = a + a * t * (-1.f / 6 + t * (1.f / 120 + t * (-1.f / 5040 + t * p)));
    four q = 1.f / 40320 - t * (1.f / 3628800);
    four c = 1.f + t * (-.5f + t * (1.f / 24 + t * (-1.f / 720 + t * q)));
    return (vector){ c, s };
}
static inline vector spatial_scale(vector v, four g) { return (vector){ v.re * g, v.im * g }; }

static void spatial_split(spatial *x, pair *front, pair *side, float room) {
    float eligible = 0;
    for (unsigned k = 0; k < FREQ; ++k) {
        spatial_bin *b = x->stream.bin + k;
        const spatial_bin *l = k ? b - 1 : b, *r = k + 1 < FREQ ? b + 1 : b;
        float rise = (l->rise + 2 * b->rise + r->rise) * .25f;
        float hit = x->stream.impact;
        if (rise < hit) hit = rise;
        float arc = .91f * x->stream.scene.arc * b->detail * (1 - .78f * rise);
        x->angle[k] = (four){ (l->mid + 2 * b->mid + r->mid) * .25f * arc,
                              (l->side + 2 * b->side + r->side) * .25f * arc, 0, 0 };
        x->gain[k] = (four){ (l->send_mid + 2 * b->send_mid + r->send_mid) * .25f,
                             (l->send_side + 2 * b->send_side + r->send_side) * .25f,
                             (l->width + 2 * b->width + r->width) * .25f, 1 + x->dynamics * hit };
        const covariance *v = x->line + k;
        float energy = v->l + v->r;
        float mid = x->gain[k][0], lateral = x->gain[k][1];
        /* Leave a small, isolated high-frequency decay eligible. A strong
         * coherent centre, pan or opposed signal is ineligible even here. */
        float direct = unit(2 * v->re / (energy + 1e-17f));
        float oppose = unit(-2 * v->re / (energy + 1e-17f));
        float detail = (1 - direct * direct) * (1 - oppose * oppose) * (1 - .92f * rise);
        mid *= detail;
        lateral *= detail;
        x->gain[k][0] = mid;
        x->gain[k][1] = lateral;
        eligible +=
            .5f * ((energy + 2 * v->re) * mid * mid + (energy - 2 * v->re) * lateral * lateral);
    }
    scene_state *s = &x->stream.scene;
    double *end = x->power[FREQ];
    float fraction = eligible / (end[0] + end[1] + 1e-15);
    /* Maximum input energy for the separate Zenith bank. Its broad
     * sensitivity is about 0.38 times that of the main bank. */
    float ceiling = __builtin_sqrtf(unit(.0256f / (fraction + 1e-16f)));
    s->cap = track_power(s->cap, ceiling, s->frames == 1 || ceiling < s->cap ? 1.f : .13f);
    if (fraction < 1e-11f) room = 0;
    room *= s->cap;
    for (unsigned k = 0; k < SHORT_BINS; ++k) {
        /* Fold the two negative frequencies back onto their positive partners. */
        four m = x->gain[k], d = x->gain[HOP + k], width = x->gain[2 * HOP - k],
             lift = x->gain[HOP - k];
        transpose(&m, &d, &width, &lift);
        /* Take the reflection signal before adding impact gain. Its
         * envelope must never turn down the common signal or alter width. */
        vector l = unpack(&front[k].l), r = unpack(&front[k].r);
        vector sm = spatial_scale(add(l, r), m * (.5f * room));
        vector sd = spatial_scale(sub(l, r), d * (.5f * room));
        vector fm = spatial_scale(add(l, r), .5f * lift);
        vector fd = spatial_scale(sub(l, r), .5f * lift * (1.f + width));
        /* Return the unrotated front plus a separately gated correction.
         * Rotating only the change keeps the whole front when the gate shuts. */
        four a = x->angle[k], b = x->angle[HOP + k], c = x->angle[2 * HOP - k],
             e = x->angle[HOP - k];
        transpose(&a, &b, &c, &e);
        vector common = spatial_rotation(a * 1.50f), difference = spatial_rotation(b * .80f);
        vector cm = spatial_scale(fm, common.re - 1.f);
        vector cd = spatial_scale(fd, difference.re - 1.f);
        vector lm = spatial_scale(fm, common.im);
        vector ld = spatial_scale(fd, 1.13f * difference.im);
        pack(&x->change[k].l, add(cm, cd));
        pack(&x->change[k].r, sub(cm, cd));
        pack(&x->lateral_bins[k].l, add(lm, ld));
        pack(&x->lateral_bins[k].r, sub(lm, ld));
        pack(&front[k].l, add(fm, fd));
        pack(&front[k].r, sub(fm, fd));
        pack(&side[k].l, add(sm, sd));
        pack(&side[k].r, sub(sm, sd));
    }
}

static void spatial_synthesize(struct surround *s, const pair *spectrum, float *overlap,
                               float *out) {
    inverse(s, spectrum, WINDOW);
    /* split_fft doubles both real spectra. The inverse stores L - iR. */
    for (unsigned i = 0; i < WINDOW; i += 4) {
        four w = LOAD(s->spatial->window + i) * (1.f / (2 * WINDOW));
        vector v = unpack(s->work + i / 4);
        four l = v.re * w, r = -v.im * w;
        if (i < PRE) {
            l += LOAD(overlap + i);
            r += LOAD(overlap + PRE + i);
        }
        if (i < HOP)
            interleave(out + 2 * i, l, r);
        else {
            STORE(overlap + i - HOP, l);
            STORE(overlap + PRE + i - HOP, r);
        }
    }
}

#include "field.inc"
#include "studio.inc"

static void spatial_hop(struct surround *s, unsigned at, unsigned start) {
    spatial *x = s->spatial;
    spatial_stream *v = &x->stream;
    const float *in = v->signal + 2 * (DIRECT + start);
    for (unsigned i = 0; i < WINDOW; i += 4) {
        vector a = stereo_pair(in + 2 * i);
        a.re = spatial_flush(a.re, spatial_floor);
        a.im = spatial_flush(a.im, spatial_floor);
        pack(s->work + i / 4, spatial_scale(a, LOAD(x->window + i)));
    }
    /* Unlike a convolution partition, the full analysis window is populated. */
    stage(s->work, s->phase, WINDOW / 16, 0, WINDOW);
    split_fft(s, s->sum, WINDOW);
    spatial_power(x, s->sum);
    int id = s->key % ROOM_COUNT;
    spatial_impact(x);
    if (id == ROOM_STUDIO)
        studio_split(x, s->sum, s->past, in);
    else if (id == ROOM_FIELD)
        field_split(x, s->sum, s->past, in);
    else {
        spatial_angles(x);
        spatial_split(x, s->sum, s->past, room_permission(x, in));
    }
    const pair *paths[] = { s->sum, s->past, x->change, x->lateral_bins };
    float *inputs[] = { s->input, v->side, v->change, v->lateral };
    for (unsigned i = 0; i < (id == ROOM_SPATIAL ? 4 : 2); ++i) {
        float *out = inputs[i] + 2 * at;
        spatial_synthesize(s, paths[i], v->overlap[i], out);
        if (v->skip) memset(out, 0, 2 * HOP * sizeof *out);
    }
    if (v->skip) --v->skip;
}

/* A linked envelope on the wet output absorbs energy already in flight.
 * Close over one hop, reopen gradually. No change to the front signal. */
static void mix_return(spatial_stream *r, unsigned at) {
    scene_state *s = &r->scene;
    for (unsigned j = 0; j < 2; ++j) {
        float from = s->return_gain, to = s->return_target[j];
        if (to > from) to = from + .115f * (to - from);
        if (to > .99999f) to = 1;
        s->return_gain = to;
        for (unsigned i = 0; i < HOP; ++i) {
            float gain = from + (to - from) * smooth_level((float)(i + 1) / HOP);
            unsigned k = 2 * (j * HOP + i);
            for (unsigned ear = 0; ear < 2; ++ear)
                r->ready[k + ear] += gain * (r->wet_early[k + ear] + r->wet_late[2 * at + k + ear]);
        }
    }
}
