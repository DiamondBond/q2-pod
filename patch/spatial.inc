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
    float energy, mid, side, width, rise;
} spatial_bin;
typedef struct {
    unsigned skip;
    float signal[2 * (DIRECT + PRE + EARLY)];
    float overlap[2][2 * PRE], side[2 * BLOCK], late[2 * BLOCK], ready[2 * EARLY];
    spatial_bin bin[FREQ];
    float floor[3], impact;
} spatial_stream;
typedef struct spatial {
    bank room, early;
    unsigned direct, bass, body, top;
    float window[WINDOW], taper[FREQ];
    unsigned short lo[FREQ], hi[FREQ];
    float width, dynamics;
    double power[FREQ + 1][4];
    covariance line[FREQ];
    four gain[FREQ];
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
                            unsigned count) {
    for (unsigned i = 0; i < count; ++i) {
        int centre = ((int)(at + i) - 19) * DOWN + DIRECT * UP;
        int j = (centre + UP - 1 - LOBE) / UP;
        if (j < 0) j = 0;
        four v = { 0 };
        for (int p = centre - j * UP; p >= -LOBE && j < 32768; p -= UP, ++j)
            v += LOAD(in + 4 * j) * kernel[p < 0 ? -p : p];
        STORE(out + 4 * i, v);
    }
}

static float unit(float x) { return x > 0 ? (x < 1 ? x : 1) : 0; }
static float raised(float x) { return .5 - .5 * cos(3.141592653589793 * unit(x)); }

static void spatial_prepare(spatial *x, unsigned rate) {
    x->direct = direct_frame(rate);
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

/* One-sided cross-power in frequency order. The upper two lanes are
 * conjugates. Wide prefix sums keep a large bass hit from erasing quiet
 * high-frequency detail in the difference between two sums. */
static void spatial_power(spatial *x, const pair *spectrum) {
    for (unsigned k = 0; k < FREQ; ++k) {
        unsigned i = k % HOP, lane = k / HOP;
        int flip = i > HOP / 2;
        if (flip) i = HOP - i, lane = 3 - lane;
        const pair *p = spectrum + i;
        float a = p->l.re[lane], b = p->l.im[lane], c = p->r.re[lane], d = p->r.im[lane];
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

/* Split using neighbourhood coherence. Smart Width also
 * checks each individual frequency, where a time-panned source remains
 * coherent even if it has different phase across neighbouring bins. */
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
        float extra = 0;
        if (x->width) {
            float line = coherence(&b->line, __builtin_sqrtf(b->line.l * b->line.r));
            float room = unit(1.15f - 3 * opposed);
            extra = x->width * g * room * unit(3 * diffuse - .20f) * unit(3 * (.94f - line));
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
    four t = a * a;
    four p = 1.f / 362880 - t * (1.f / 39916800);
    four s = a + a * t * (-1.f / 6 + t * (1.f / 120 + t * (-1.f / 5040 + t * p)));
    four q = 1.f / 40320 - t * (1.f / 3628800);
    four c = 1.f + t * (-.5f + t * (1.f / 24 + t * (-1.f / 720 + t * q)));
    return (vector){ c, s };
}
static inline vector spatial_scale(vector v, four g) { return (vector){ v.re * g, v.im * g }; }

static void spatial_split(spatial *x, pair *front, pair *side) {
    for (unsigned k = 0; k < FREQ; ++k) {
        spatial_bin *b = x->stream.bin + k;
        const spatial_bin *l = k ? b - 1 : b, *r = k + 1 < FREQ ? b + 1 : b;
        float rise = (l->rise + 2 * b->rise + r->rise) * .25f;
        float hit = x->stream.impact;
        if (rise < hit) hit = rise;
        x->gain[k] =
            (four){ (l->mid + 2 * b->mid + r->mid) * .25f, (l->side + 2 * b->side + r->side) * .25f,
                    (l->width + 2 * b->width + r->width) * .25f, 1 + x->dynamics * hit };
    }
    for (unsigned k = 0; k < SHORT_BINS; ++k) {
        /* Fold the two negative frequencies back onto their positive partners. */
        four m = x->gain[k], d = x->gain[HOP + k], width = x->gain[2 * HOP - k],
             lift = x->gain[HOP - k];
        transpose(&m, &d, &width, &lift);
        vector l = unpack(&front[k].l), r = unpack(&front[k].r);
        vector mid = spatial_scale(add(l, r), lift), diff = spatial_scale(sub(l, r), lift);
        vector common = spatial_rotation(m), difference = spatial_rotation(d);
        vector fm = spatial_scale(mid, common.re * .5f);
        vector fd = spatial_scale(diff, difference.re * .5f);
        vector sm = spatial_scale(mid, common.im * .5f);
        vector sd = spatial_scale(diff, difference.im * (.5f * 1.13f) * (1.f + width));
        pack(&front[k].l, add(fm, fd));
        pack(&front[k].r, sub(fm, fd));
        pack(&side[k].l, add(sm, sd));
        pack(&side[k].r, sub(sm, sd));
    }
}

static void spatial_synthesize(struct surround *s, const pair *spectrum, float *overlap, float *out) {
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

static void spatial_hop(struct surround *s, unsigned at, unsigned start) {
    spatial *x = s->spatial;
    spatial_stream *v = &x->stream;
    const float *in = v->signal + 2 * (DIRECT + start);
    for (unsigned i = 0; i < WINDOW; i += 4)
        pack(s->work + i / 4, spatial_scale(stereo_pair(in + 2 * i), LOAD(x->window + i)));
    /* Unlike a convolution partition, the full analysis window is populated. */
    stage(s->work, s->phase, WINDOW / 16, 0, WINDOW);
    split_fft(s, s->sum, WINDOW);
    spatial_power(x, s->sum);
    spatial_impact(x);
    spatial_angles(x);
    spatial_split(x, s->sum, s->past);
    float *front = s->input + 2 * at, *side = v->side + 2 * at;
    spatial_synthesize(s, s->sum, v->overlap[0], front);
    spatial_synthesize(s, s->past, v->overlap[1], side);
    if (v->skip) {
        --v->skip;
        memset(front, 0, 2 * HOP * sizeof *front);
        memset(side, 0, 2 * HOP * sizeof *side);
    }
}
