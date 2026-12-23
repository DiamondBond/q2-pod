/* Realistic Surround. Joe0Bloggs' four speaker-to-ear responses, as used in JamesDSP
 * (assets/surround/surround-notice.txt). One stereo FFT per direction per block, with
 * the long impulse split into blocks so we can use the whole recording without waiting
 * for a block of future samples. No allocation or file access in steady playback. */
#include "peq.h"

enum { BLOCK = 2048, N = 2 * BLOCK, PARTS = 32768 / BLOCK, BINS = BLOCK / 4 + 1 };
/* 4096 = 4^6. Work on four complex values at once, keeping the real and imaginary
 * parts in separate registers. A spectrum stores just one group from each pair of
 * opposite frequencies, plus the two groups that are their own partners. */
typedef struct {
    float re[4], im[4];
} group;
typedef struct {
    group l, r;
} pair;
typedef struct {
    pair bin[BINS];
} spectrum;
typedef struct {
    struct {
        pair left, right;
    } bin[BINS];
} response;

struct surround {
    response h[PARTS];
    spectrum history[PARTS], past, sum;
    group work[N / 4], phase[N / 4];
    unsigned rev[N / 4];
    unsigned count, next, filled, have; /* partitions, write slot, past blocks, current frames */
    float input[2 * BLOCK];
    union {
        float raw[4 * BLOCK]; /* the four-channel WAVE read buffer at open */
        group overlap[BLOCK / 4];
    };
    int wet;
    float peak, release;
};

typedef float four __attribute__((vector_size(16), aligned(4), may_alias));
typedef int words __attribute__((vector_size(16)));
#ifdef __mips_msa
/* Clang scalarizes ordinary vector loads and spills them to the stack on MIPS. */
#define LOAD(p) ((four)__builtin_msa_ld_w((void *)(p), 0))
#define STORE(p, v) __builtin_msa_st_w((words)(v), (p), 0)
#else
#define LOAD(p) (*(const four *)(p))
#define STORE(p, v) (*(four *)(p) = (v))
#endif

typedef struct {
    four re, im;
} vector;
static inline vector unpack(const group *a) { return (vector){ LOAD(a->re), LOAD(a->im) }; }
static inline void pack(group *a, vector b) {
    STORE(a->re, b.re);
    STORE(a->im, b.im);
}
static inline vector product(vector a, vector b) {
    return (vector){ a.re * b.re - a.im * b.im, a.re * b.im + a.im * b.re };
}
/* A quarter turn clockwise (multiply by -i). */
static inline vector turn(vector a) { return (vector){ a.im, -a.re }; }
static inline vector add(vector a, vector b) { return (vector){ a.re + b.re, a.im + b.im }; }
static inline vector sub(vector a, vector b) { return (vector){ a.re - b.re, a.im - b.im }; }

static inline void butterfly(vector *a, vector *b, vector *c, vector *d) {
    vector e = add(*a, *c), f = sub(*a, *c), g = add(*b, *d), h = turn(sub(*b, *d));
    *a = add(e, g);
    *b = add(f, h);
    *c = sub(e, g);
    *d = sub(f, h);
}

/* The forward radix-4 FFT decimates in frequency. The inverse walks the same stages
 * backwards, so they can use the same order of bins without a separate shuffle. */
static __attribute__((noinline)) void stage(group *restrict x, const group *restrict phase,
                                            unsigned s, int inverse) {
    const group *p = phase + s;
    /* Reuse the same three rotations across every group at this offset. */
    for (unsigned j = 0; j < s; ++j, p += 3) {
        vector u = unpack(p), v = unpack(p + 1), w = unpack(p + 2);
        for (unsigned k = 0; k < N / 4; k += 4 * s) {
            group *o = &x[k + j];
            vector a = unpack(o), b = unpack(o + s), c = unpack(o + 2 * s), d = unpack(o + 3 * s);
            if (inverse) {
                b = product(b, u);
                c = product(c, v);
                d = product(d, w);
            }
            butterfly(&a, &b, &c, &d);
            if (!inverse) {
                b = product(b, u);
                c = product(c, v);
                d = product(d, w);
            }
            pack(o, a);
            pack(o + s, b);
            pack(o + 2 * s, c);
            pack(o + 3 * s, d);
        }
    }
}
/* Put the four lanes of each group in different registers for its last butterfly.
 * The MSA interleaves are the same 4 x 4 transpose as the host shuffles. */
static inline void transpose(four *a, four *b, four *c, four *d) {
#ifdef __mips_msa
    typedef long long wide __attribute__((vector_size(16)));
    wide w = (wide)__builtin_msa_ilvr_w((words)*b, (words)*a);
    wide x = (wide)__builtin_msa_ilvl_w((words)*b, (words)*a);
    wide y = (wide)__builtin_msa_ilvr_w((words)*d, (words)*c);
    wide z = (wide)__builtin_msa_ilvl_w((words)*d, (words)*c);
    *a = (four)__builtin_msa_ilvr_d(y, w);
    *b = (four)__builtin_msa_ilvl_d(y, w);
    *c = (four)__builtin_msa_ilvr_d(z, x);
    *d = (four)__builtin_msa_ilvl_d(z, x);
#else
    four w = __builtin_shufflevector(*a, *b, 0, 4, 1, 5),
         x = __builtin_shufflevector(*a, *b, 2, 6, 3, 7);
    four y = __builtin_shufflevector(*c, *d, 0, 4, 1, 5),
         z = __builtin_shufflevector(*c, *d, 2, 6, 3, 7);
    *a = __builtin_shufflevector(w, y, 0, 1, 4, 5);
    *b = __builtin_shufflevector(w, y, 2, 3, 6, 7);
    *c = __builtin_shufflevector(x, z, 0, 1, 4, 5);
    *d = __builtin_shufflevector(x, z, 2, 3, 6, 7);
#endif
}
static __attribute__((noinline)) void fft4(group *x) {
    for (unsigned k = 0; k < N / 4; k += 4) {
        vector a = unpack(&x[k]), b = unpack(&x[k + 1]), c = unpack(&x[k + 2]),
               d = unpack(&x[k + 3]);
        transpose(&a.re, &b.re, &c.re, &d.re);
        transpose(&a.im, &b.im, &c.im, &d.im);
        butterfly(&a, &b, &c, &d);
        transpose(&a.re, &b.re, &c.re, &d.re);
        transpose(&a.im, &b.im, &c.im, &d.im);
        pack(&x[k], a);
        pack(&x[k + 1], b);
        pack(&x[k + 2], c);
        pack(&x[k + 3], d);
    }
}

static inline vector ear(vector sum, vector l, vector a, vector r, vector b) {
    return (vector){ sum.re + l.re * a.re - l.im * a.im + r.re * b.re - r.im * b.im,
                     sum.im + l.re * a.im + l.im * a.re + r.re * b.im + r.im * b.re };
}

/* Add one block through all four paths. Keeping this loop separate and unrolling it
 * lets Clang hoist the large array offsets out of the inner loop on MIPS. */
static __attribute__((noinline)) void accumulate(spectrum *out, const spectrum *sum,
                                                 const spectrum *x, const response *h) {
#ifdef __clang__
#pragma clang loop unroll_count(4)
#endif
    for (unsigned k = 0; k < BINS; ++k) {
        const pair *p = &x->bin[k], *prev = &sum->bin[k];
        const pair *l = &h->bin[k].left, *r = &h->bin[k].right;
        pair *o = &out->bin[k];
        vector u = unpack(&p->l), v = unpack(&p->r);
        vector left = ear(unpack(&prev->l), u, unpack(&l->l), v, unpack(&r->l));
        vector right = ear(unpack(&prev->r), u, unpack(&l->r), v, unpack(&r->r));
        pack(&o->l, left);
        pack(&o->r, right);
    }
}

#ifdef __mips_msa
#define REVERSE(v, dc)                                                                             \
    ((dc) ? (four)__builtin_msa_shf_w((words)(v), 108) : (four)__builtin_msa_shf_w((words)(v), 27))
#else
#define REVERSE(v, dc)                                                                             \
    ((dc) ? __builtin_shufflevector(v, v, 0, 3, 2, 1) : __builtin_shufflevector(v, v, 3, 2, 1, 0))
#endif

/* Deinterleave four stereo frames directly into the first butterfly. */
static inline vector stereo_pair(const float *a) {
    four l = LOAD(a), r = LOAD(a + 4);
    return (vector){ __builtin_shufflevector(l, r, 0, 2, 4, 6),
                     __builtin_shufflevector(l, r, 1, 3, 5, 7) };
}

/* A complex FFT of L+iR. Pair bins k and -k to recover both real transforms.
 * A group holds k, k+N/4, k+N/2 and k+3N/4. The group at N/4-k, reversed,
 * contains their negative frequencies (at DC, leave the first lane in place). */
static __attribute__((noinline)) void forward(struct surround *s, spectrum *out) {
    group *x = s->work;
    /* First stage: the other half of the block is all zero. */
    for (unsigned i = 0; i < N / 16; ++i) {
        const group *p = &s->phase[N / 16 + 3 * i];
        vector u = stereo_pair(s->input + 8 * i), v = stereo_pair(s->input + 8 * i + BLOCK);
        pack(&x[i], add(u, v));
        pack(&x[i + N / 16], product(add(u, turn(v)), unpack(p)));
        pack(&x[i + 2 * N / 16], product(sub(u, v), unpack(p + 1)));
        pack(&x[i + 3 * N / 16], product(sub(u, turn(v)), unpack(p + 2)));
    }
    for (unsigned step = N / 64; step; step /= 4) stage(x, s->phase, step, 0);
    fft4(x);
    for (unsigned k = 0; k < BINS; ++k) {
        const group *first = &x[s->rev[k]], *last = &x[s->rev[(N / 4 - k) % (N / 4)]];
        four ar = LOAD(first->re), ai = LOAD(first->im), br = LOAD(last->re), bi = LOAD(last->im);
        br = REVERSE(br, !k);
        bi = REVERSE(bi, !k);
        pair *o = &out->bin[k];
        STORE(o->l.re, ar + br);
        STORE(o->l.im, ai - bi);
        STORE(o->r.re, ai + bi);
        STORE(o->r.im, br - ar);
    }
}
/* Conjugate the combined spectrum for the inverse. The final conjugation is the
 * minus sign on the right channel when reading the result. */
static __attribute__((noinline)) void inverse(struct surround *s) {
    group *x = s->work;
    for (unsigned k = 0; k < BINS; ++k) {
        group *first = &x[s->rev[k]], *last = &x[s->rev[(N / 4 - k) % (N / 4)]];
        const pair *p = &s->sum.bin[k];
        four ar = LOAD(p->l.re), ai = LOAD(p->l.im), br = LOAD(p->r.re), bi = LOAD(p->r.im);
        STORE(first->re, ar - bi);
        STORE(first->im, -ai - br);
        if (k && k < BINS - 1) {
            STORE(last->re, REVERSE(ar + bi, 0));
            STORE(last->im, REVERSE(ai - br, 0));
        }
    }
    fft4(x);
    for (unsigned step = 1; step < N / 4; step *= 4) stage(x, s->phase, step, 1);
}

/* Base-four digit reversal and the three rotations per radix-four butterfly.
 * Compute the tables once, in double, before processing the impulse. */
static void prepare(struct surround *s) {
    for (unsigned i = 1; i < N / 4; ++i) s->rev[i] = s->rev[i / 4] / 4 + (i % 4) * (N / 16);
    for (unsigned n = 1; n < N / 4; n *= 4) {
        for (unsigned k = 1; k < 4; ++k) {
            double step = -6.283185307179586 * k / (16 * n);
            double a = cos(step), b = sin(step), r = 1, i = 0;
            for (unsigned j = 0; j < 4 * n; ++j) {
                group *w = &s->phase[n + 3 * (j / 4) + k - 1];
                w->re[j % 4] = (float)r;
                w->im[j % 4] = (float)i;
                double next = a * r - b * i;
                i = b * r + a * i;
                r = next;
            }
        }
    }
}

/* Only the two fixed IEEE float WAVE files in the read-only firmware. No conversion
 * of the listener's audio, and a missing or short file leaves the input alone. */
static int load(struct surround *s, int fd, int rate) {
    unsigned header[14], frames = rate == 44100 ? 30106 : 32768;
    if (read(fd, header, sizeof header) != sizeof header || memcmp(header, "RIFF", 4) ||
        memcmp(header + 2, "WAVEfmt ", 8) || header[4] != 16 || header[5] != 0x00040003 ||
        header[6] != (unsigned)rate || header[8] != 0x00200010 || memcmp(header + 12, "data", 4) ||
        header[13] != frames * 16)
        return 0;
    prepare(s);
    while (frames) {
        unsigned n = frames < BLOCK ? frames : BLOCK;
        float *raw = s->raw;
        response *h = &s->h[s->count++];
        if (read(fd, raw, 16 * n) != (int)(16 * n)) return 0;
        if (n < BLOCK) memset(raw + 4 * n, 0, 16 * (BLOCK - n));
        /* Take one speaker's pair from each of two consecutive four-channel frames.
         * Splitting the complex FFT doubles both real transforms. Fold 1/(2*2*N)
         * into the impulse for the two forward transforms and the unscaled inverse. */
        for (unsigned side = 0; side < 2; ++side) {
            for (unsigned i = 0; i < BLOCK; i += 2) {
                four a = LOAD(raw + 4 * i), b = LOAD(raw + 4 * i + 4);
                four v = side ? __builtin_shufflevector(a, b, 2, 3, 6, 7)
                              : __builtin_shufflevector(a, b, 0, 1, 4, 5);
                STORE(s->input + 2 * i, v * (1.0f / (4 * N)));
            }
            forward(s, side ? &s->sum : &s->past);
        }
        /* Plain struct copies here turn into single-word loads and stores on MIPS. */
        for (unsigned k = 0; k < BINS; ++k) {
            pack(&h->bin[k].left.l, unpack(&s->past.bin[k].l));
            pack(&h->bin[k].left.r, unpack(&s->past.bin[k].r));
            pack(&h->bin[k].right.l, unpack(&s->sum.bin[k].l));
            pack(&h->bin[k].right.r, unpack(&s->sum.bin[k].r));
        }
        frames -= n;
    }

    s->release = (float)pow(2.718281828459045, -10.0 / rate);
    return 1;
}

static struct surround *start(int rate) {
    int fd = open(
        rate == 44100 ? PEQ_ROOT "/etc/surround-44100.wav" : PEQ_ROOT "/etc/surround-48000.wav", 0);
    if (fd < 0) return 0;
    struct surround *s = calloc(1, sizeof *s);
    if (s && !load(s, fd, rate)) free(s), s = 0;
    close(fd);
    return s;
}

/* Earlier blocks contribute the same sum to every part of this block. On a short
 * decoder read, redo just the current partition with its newly available samples.
 * Return exactly the requested frames, including the first and last of a track. */
static void convolve(struct surround *s, const float *a, unsigned n) {
    if (!s->have) {
        for (unsigned i = 0; i < BINS; ++i) {
            vector z = { 0 };
            pack(&s->past.bin[i].l, z);
            pack(&s->past.bin[i].r, z);
        }
        unsigned j = s->next;
        for (unsigned k = 1; k <= s->filled; ++k) {
            j = j ? j - 1 : s->count - 1;
            accumulate(&s->past, &s->past, &s->history[j], &s->h[k]);
        }
    }
    if (!s->have && n < BLOCK) memset(s->input + 2 * n, 0, 2 * (BLOCK - n) * sizeof(float));
    float *in = s->input + 2 * s->have;
    /* Clear NaNs and infinities before they can poison the whole response. */
    unsigned i = 0;
    for (; i + 4 <= 2 * n; i += 4) {
        words v = (words)LOAD(a + i);
        STORE(in + i, (four)(v & ((v & 0x7f800000) != 0x7f800000)));
    }
    for (; i < 2 * n; ++i) in[i] = __builtin_isfinite(a[i]) ? a[i] : 0;
    spectrum *p = &s->history[s->next];
    forward(s, p);
    accumulate(&s->sum, &s->past, p, s->h);
    inverse(s);
}

/* Full-scale protection linked across the two ears. Only an overload reduces gain,
 * with immediate attack and 100 ms release. No per-sample division below threshold. */
static inline void limit(struct surround *s, float *l, float *r) {
    float a = __builtin_fabsf(*l), b = __builtin_fabsf(*r);
    float over = (a > b ? a : b) - 1;
    if (over < 0) over = 0;
    s->peak = over >= s->peak ? over : over + (s->peak - over) * s->release;
    if (s->peak > 1e-7f) {
        float gain = (1.0f - 0x1p-23f) / (1 + s->peak);
        *l *= gain, *r *= gain;
    } else
        s->peak = 0;
}

/* A group below full scale at unity gain needs only the overlap and interleave. */
static inline int output(float *a, const group *x, const group *overlap) {
    vector p = add(unpack(x), unpack(overlap));
    four l = p.re, r = -p.im;
    words above = (l > 1.0f) | (r > 1.0f) | (l < -1.0f) | (r < -1.0f);
#ifdef __mips_msa
    typedef unsigned char bytes __attribute__((vector_size(16)));
    if (__builtin_msa_bnz_v((bytes)above)) return 0;
    STORE(a, (four)__builtin_msa_ilvr_w((words)r, (words)l));
    STORE(a + 4, (four)__builtin_msa_ilvl_w((words)r, (words)l));
#else
    if (above[0] | above[1] | above[2] | above[3]) return 0;
    STORE(a, __builtin_shufflevector(l, r, 0, 4, 1, 5));
    STORE(a + 4, __builtin_shufflevector(l, r, 2, 6, 3, 7));
#endif
    return 1;
}

/* Take the wet and dry signals from the same input. During the 20 ms switch the dry
 * path can be Crossfeed, but its output never goes through the room or vice versa. */
void surround_run(stereo_dsp *d, float *a, unsigned frames, int level) {
    int on = level == FEED_SURROUND, fade = d->feed.rate / 50;
    struct surround *s = d->room;
    if (!s || !d->started) {
        if (!s) s = d->room = start(d->feed.rate);
        if (!s) {
            d->unavailable = 1;
            xfeed_run(&d->feed, a, frames, 0);
            return;
        }
        /* A new track or seek starts with the selected effect. A live switch fades in. */
        s->next = s->filled = s->have = 0;
        s->peak = 0;
        s->wet = d->started ? 0 : fade;
        memset(s->overlap, 0, sizeof s->overlap);
    }
    group *x = s->work;
    while (frames) {
        unsigned n = BLOCK - s->have;
        if (n > frames) n = frames;
        convolve(s, a, n);
        if (!on || d->feed.on) xfeed_run(&d->feed, a, n, on ? 0 : level);
        unsigned i = 0;
        if (on && s->wet == fade && !s->peak && !(s->have % 4)) {
            for (; i + 4 <= n; i += 4, a += 8) {
                unsigned k = (s->have + i) / 4;
                if (!output(a, &x[k], &s->overlap[k])) break;
            }
        }
        for (; i < n; ++i, a += 2) {
            unsigned k = s->have + i;
            const group *p = &x[k / 4], *q = &s->overlap[k / 4];
            float l = p->re[k % 4] + q->re[k % 4], r = -p->im[k % 4] - q->im[k % 4];
            limit(s, &l, &r);
            if (on && s->wet == fade) {
                a[0] = l, a[1] = r;
            } else if (s->wet || on) {
                s->wet += on ? 1 : -1;
                float mix = (float)s->wet / fade;
                a[0] += (l - a[0]) * mix;
                a[1] += (r - a[1]) * mix;
            }
        }
        frames -= n;
        if (!on && !s->wet) {
            free(s);
            d->room = 0;
            if (frames) xfeed_run(&d->feed, a, frames, level);
            return;
        }
        s->have += n;
        if (s->have == BLOCK) {
            for (unsigned k = 0; k < BLOCK / 4; ++k)
                pack(&s->overlap[k], unpack(&x[k + BLOCK / 4]));
            s->have = 0;
            if (++s->next == s->count) s->next = 0;
            if (s->filled + 1 < s->count) ++s->filled;
        }
    }
}
