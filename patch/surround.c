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

/* Modified to load the DSE Field and Studio front and reflection paths. */
/* Realistic Surround. DSE 1.0 uses Joe0Bloggs' four speaker-to-ear responses, as used in
 * JamesDSP (assets/surround/surround-notice.txt). One stereo FFT per direction per block, with
 * the long impulse split into blocks so we can use the whole recording without waiting
 * for a block of future samples. No allocation or file access in steady playback. */
#include "peq.h"

enum {
    BLOCK = 2048,
    N = 2 * BLOCK,
    PARTS = 32768 / BLOCK,
    BINS = BLOCK / 4 + 1,
    EARLY = BLOCK / 4,
    SHORT_BINS = EARLY / 4 + 1,
    SPLIT = BLOCK / EARLY,
    TOTAL_BINS = BINS * (PARTS - 1) + SPLIT * SHORT_BINS
};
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
    pair left, right;
} response;
typedef struct bank {
    response *h;
    pair *history;
    unsigned next, count, filled; /* write slot, number of partitions, history in use */
    /* Additional inputs share this output transform and overlap. */
    struct bank *extra;
    const float *input;
    group overlap[BLOCK / 4];
} bank;

/* At 2x, 4x and 8x the response rate, apply only the change made by the room to
 * a delayed full-rate signal. Frequencies above the transition pass through. Each 2:1
 * stage uses a symmetric half-band filter. Its centre tap is 1/2, every other
 * tap on that phase is zero. Store the outer half of the other phase at gain 2.
 * Remez, 4*k - 1 taps. Equal weights, grid density 64, stop edge at rate/2 - pass.
 * Normalize the nonzero phase to unity. The two outer stages serve both families. */
/* 88200 Hz, pass to 20000 Hz */
static const float half_88[] = {
    -3.00137259e-07f, 6.97700216e-07f,  -1.4878899e-06f,  2.8460795e-06f,   -5.05424987e-06f,
    8.49386015e-06f,  -1.36677236e-05f, 2.12273662e-05f,  -3.20005165e-05f, 4.70237501e-05f,
    -6.75747506e-05f, 9.5209034e-05f,   -0.000131795488f, 0.000179555456f,  -0.000241099697f,
    0.000319468003f,  -0.000418166106f, 0.000541204587f,  -0.000693135429f, 0.000879091327f,
    -0.00110482436f,  0.00137675053f,   -0.00170199829f,  0.00208847038f,   -0.00254491973f,
    0.00308105326f,   -0.00370766921f,  0.00443684915f,   -0.00528222555f,  0.00625935569f,
    -0.00738624902f,  0.00868411921f,   -0.010178457f,    0.011900587f,     -0.0138899535f,
    0.016197551f,     -0.0188911837f,   0.0220637619f,    -0.0258468967f,   0.0304341f,
    -0.0361225829f,   0.043393638f,     -0.0530806892f,   0.0667614192f,    -0.0878219455f,
    0.125074968f,     -0.21085006f,     0.636166513f,
};
/* 96000 Hz, pass to 20000 Hz */
static const float half_96[] = {
    -4.19057159e-07f, 1.77739412e-06f,  -5.38097765e-06f, 1.35259052e-05f,  -3.00778684e-05f,
    6.11436553e-05f,  -0.000115889248f, 0.000207484598f,  -0.000354144518f, 0.000580229564f,
    -0.000917367754f, 0.00140557566f,   -0.00209438894f,  0.00304408581f,   -0.00432719802f,
    0.00603070157f,   -0.0082595991f,   0.0111431852f,    -0.0148463426f,   0.0195903759f,
    -0.0256925188f,   0.0336443335f,    -0.0442782566f,   0.0591588654f,    -0.0816469714f,
    0.120518476f,     -0.208056211f,    0.635224998f,
};
/* 176400 Hz, pass to 23000 Hz */
static const float half_176[] = {
    2.86564027e-05f, -0.000271798024f, 0.00139128708f, -0.00505227922f, 0.0145682115f,
    -0.0357582495f,  0.0797048807f,    -0.179597244f,  0.624986529f,
};
/* 352800 Hz, pass to 23000 Hz */
static const float half_352[] = {
    0.000781576615f, -0.00776341325f, 0.0388473123f, -0.140274361f, 0.608408868f,
};

enum {
    HIGH_BLOCK = BLOCK * 2,
    BATCH = 32, /* stereo frames, two per MSA register */
    WING = sizeof half_88 / sizeof *half_88,
    LEVELS = 3,
    MAX_FACTOR = 1 << LEVELS,
    MAX_DELAY = (20 + WING * 4) * MAX_FACTOR
};
typedef struct {
    const float *coeff;
    unsigned k;
    float even[2 * (WING + BLOCK + 1)], odd[2 * (2 * WING + BLOCK + BATCH)];
    float low[2 * (2 * WING + BLOCK + BATCH)];
} halfband;
typedef struct {
    float late[2 * BLOCK];
    halfband filter[LEVELS];
    unsigned levels, delay, pending;
    float *dry;
} __attribute__((aligned(8))) high_rate;

enum {
    PEAK_DELAY = 4 * BATCH,
    WING2 = sizeof half_176 / sizeof(float),
    WING4 = sizeof half_352 / sizeof(float),
    PEAK_LAG = (8 * WING + 4 * WING2 + 2 * WING4 + 7) / 8
};
typedef struct {
    float audio[2 * (PEAK_DELAY + BATCH)]; /* full-rate stereo, including the group being read */
    float twice[4 * (WING2 + BATCH)], quad[4 * (WING4 + 2 * BATCH)];
    struct {
        float level[4], curve[4];
    } bound[PEAK_DELAY / BATCH];
    float prev[4], goal, from, recent;
    int hold, cold;
    unsigned at;
} true_peak;
static const float x_ceiling = .89125094f; /* 10^(-1/20), -1 dBTP */

/* DSE 1.0 and DSE Pro share the same length and direct arrival at each rate.
 * Check the interleaved floats too, as their headers are identical. */
typedef struct {
    const char *path;
    unsigned checksum;
} room_file;
static const room_file files[ROOM_COUNT][3] = {
    [ROOM_CLASSIC] = { { PEQ_ROOT "/etc/surround-44100.wav", 0x2bceb7aa },
                       { PEQ_ROOT "/etc/surround-48000.wav", 0x2e914d7a } },
    [ROOM_X] = { { PEQ_ROOT "/etc/room-x-44100.wav", 0x16bf0f3a },
                 { PEQ_ROOT "/etc/room-x-48000.wav", 0x703ed733 } },
    /* Convert all three DSE X paths once at load for the 44.1 family. */
    [ROOM_SPATIAL] = { { PEQ_ROOT "/etc/spatial-48000.wav", 0x8cb1171c },
                       { PEQ_ROOT "/etc/spatial-zenith-48000.wav", 0xc4f7e0dd },
                       { PEQ_ROOT "/etc/spatial-side-48000.wav", 0x499f199b } },
    [ROOM_FIELD] = { { PEQ_ROOT "/etc/field-48000.wav", 0xd18100ec },
                     { PEQ_ROOT "/etc/field-room-48000.wav", 0x6e820633 } },
    [ROOM_STUDIO] = { { PEQ_ROOT "/etc/studio-48000.wav", 0xab176a08 },
                      { PEQ_ROOT "/etc/studio-room-48000.wav", 0x3759ffd6 } },
};

typedef struct {
    float focus, last;
    int lag;
    float evidence, cut;
    float width, lift;
} ambience;

struct surround {
    int key;
    pair past[BINS], sum[BINS];
    group work[N / 4], phase[N / 4];
    unsigned rev[N / 4];
    bank room, early;
    struct spatial *spatial;
    response *reflections;
    float applied[SPLIT - 1], lifted[SPLIT - 1];
    ambience air;
    unsigned have;
    float input[2 * BLOCK];
    /* Room output, also the four-channel WAVE buffer at open. Leave space for
     * the last reconstructed group and a partial vector. */
    float samples[2 * (HIGH_BLOCK + MAX_FACTOR + 2)];
    true_peak detector;
    attack_guard guard;
    int wet, soft;    /* frames into the switch, and left of the input's fade in */
    unsigned factor;  /* native frames per room frame */
    high_rate high[]; /* only allocated above 48 kHz */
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
                                            unsigned s, int inverse, unsigned size) {
    const group *p = phase + s;
    /* Reuse the same three rotations across every group at this offset. */
    for (unsigned j = 0; j < s; ++j, p += 3) {
        vector u = unpack(p), v = unpack(p + 1), w = unpack(p + 2);
        for (unsigned k = 0; k < size / 4; k += 4 * s) {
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
static __attribute__((noinline)) void fft4(group *x, unsigned size) {
    for (unsigned k = 0; k < size / 4; k += 4) {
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
static __attribute__((noinline)) void accumulate(pair *out, const pair *sum, const pair *x,
                                                 const response *h, unsigned bins) {
#ifdef __clang__
#pragma clang loop unroll_count(4)
#endif
    for (unsigned k = 0; k < bins; ++k) {
        const pair *p = &x[k], *prev = &sum[k];
        const pair *l = &h[k].left, *r = &h[k].right;
        pair *o = &out[k];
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
 * contains their negative frequencies (at DC, leave the first lane in place).
 * The 1024-point FFT drops one base-four digit from the reversal table. */
static void split_fft(struct surround *s, pair *out, unsigned size) {
    unsigned shift = size == N ? 0 : 2, mask = (N / 4 >> shift) - 1;
    group *x = s->work;
    for (unsigned step = size / 64; step; step /= 4) stage(x, s->phase, step, 0, size);
    fft4(x, size);
    for (unsigned k = 0; k < size / 8 + 1; ++k) {
        const group *first = &x[s->rev[k] >> shift], *last = &x[s->rev[-k & mask] >> shift];
        four ar = LOAD(first->re), ai = LOAD(first->im), br = LOAD(last->re), bi = LOAD(last->im);
        br = REVERSE(br, !k);
        bi = REVERSE(bi, !k);
        pair *o = &out[k];
        STORE(o->l.re, ar + br);
        STORE(o->l.im, ai - bi);
        STORE(o->r.re, ai + bi);
        STORE(o->r.im, br - ar);
    }
}

static __attribute__((noinline)) void forward(struct surround *s, const float *in, pair *out,
                                              unsigned size) {
    group *x = s->work;
    /* First stage: the other half of the block is all zero. */
    for (unsigned i = 0; i < size / 16; ++i) {
        const group *p = &s->phase[size / 16 + 3 * i];
        vector u = stereo_pair(in + 8 * i), v = stereo_pair(in + 8 * i + size / 2);
        pack(&x[i], add(u, v));
        pack(&x[i + size / 16], product(add(u, turn(v)), unpack(p)));
        pack(&x[i + 2 * size / 16], product(sub(u, v), unpack(p + 1)));
        pack(&x[i + 3 * size / 16], product(sub(u, turn(v)), unpack(p + 2)));
    }
    split_fft(s, out, size);
}

/* Conjugate the combined spectrum for the inverse. The final conjugation is the
 * minus sign on the right channel when reading the result. */
static __attribute__((noinline)) void inverse(struct surround *s, const pair *spectrum,
                                              unsigned size) {
    unsigned shift = size == N ? 0 : 2, mask = (N / 4 >> shift) - 1;
    group *x = s->work;
    for (unsigned k = 0; k < size / 8 + 1; ++k) {
        group *first = &x[s->rev[k] >> shift], *last = &x[s->rev[-k & mask] >> shift];
        const pair *p = &spectrum[k];
        four ar = LOAD(p->l.re), ai = LOAD(p->l.im), br = LOAD(p->r.re), bi = LOAD(p->r.im);
        STORE(first->re, ar - bi);
        STORE(first->im, -ai - br);
        if (k && k < size / 8) {
            STORE(last->re, REVERSE(ar + bi, 0));
            STORE(last->im, REVERSE(ai - br, 0));
        }
    }
    fft4(x, size);
    for (unsigned step = 1; step < size / 4; step *= 4) stage(x, s->phase, step, 1, size);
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

/* Align the full-rate signal with the same-ear peak in the recording. */
static unsigned direct_frame(int rate) { return rate == 44100 ? 19 : 20; }
static unsigned room_frames(int rate) { return rate == 44100 ? 30106 : 32768; }

static void response_fft(struct surround *s, response *h, const float *raw, unsigned block,
                         float gain) {
    unsigned bins = block / 4 + 1;
    /* Take one speaker's pair from each of two consecutive four-channel frames.
     * Splitting the complex FFT doubles both real transforms. Fold 1/(2*2*N)
     * into the impulse for the two forward transforms and the unscaled inverse. */
    for (unsigned side = 0; side < 2; ++side) {
        for (unsigned i = 0; i < block; i += 2) {
            four a = LOAD(raw + 4 * i), b = LOAD(raw + 4 * i + 4);
            four v = side ? __builtin_shufflevector(a, b, 2, 3, 6, 7)
                          : __builtin_shufflevector(a, b, 0, 1, 4, 5);
            STORE(s->input + 2 * i, v * (gain / (8 * block)));
        }
        forward(s, s->input, side ? s->sum : s->past, 2 * block);
    }
    /* Plain struct copies here turn into single-word loads and stores on MIPS. */
    for (unsigned k = 0; k < bins; ++k) {
        pack(&h[k].left.l, unpack(&s->past[k].l));
        pack(&h[k].left.r, unpack(&s->past[k].r));
        pack(&h[k].right.l, unpack(&s->sum[k].l));
        pack(&h[k].right.r, unpack(&s->sum[k].r));
    }
}

/* Prepare just the part of the response we can adjust. The direct
 * sound, the first reflections and the long decay are outside the taper. A
 * forward and backward 850 Hz high-pass leaves bass summation alone. */
static void reflections(struct surround *s, unsigned block, float gain, int rate) {
    float *x = s->samples;
    float g = 3.14159265f * 850 / rate, norm = 1 / (1 + g);
    for (int pass = 0; pass < 2; ++pass) {
        four low = { 0 };
        for (int i = 0; i < BLOCK; ++i) {
            float *p = x + 4 * (pass ? BLOCK - 1 - i : i);
            four high = (LOAD(p) - low) * norm;
            low += (2 * g) * high;
            STORE(p, high);
        }
    }
    for (int i = 0; i < BLOCK; ++i) {
        float ms = (i - (int)direct_frame(rate)) * (1000.f / rate);
        float t = ms < 16 ? (ms - 11.5f) / 4.5f : (42 - ms) / 10;
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        STORE(x + 4 * i, LOAD(x + 4 * i) * (t * t * (3 - 2 * t)));
    }
    /* At high rates the first short partition is entirely before the taper. */
    unsigned bins = block / 4 + 1;
    response *h = s->reflections;
    response *base = block == EARLY ? s->early.h : s->room.h;
    for (unsigned k = block == EARLY; k * block < BLOCK; ++k) {
        response_fft(s, h, x + 4 * k * block, block, gain);
        memcpy(h + bins, base + k * bins, bins * sizeof *h);
        h += 2 * bins;
    }
}

static inline void interleave(float *a, four l, four r) {
#ifdef __mips_msa
    STORE(a, (four)__builtin_msa_ilvr_w((words)r, (words)l));
    STORE(a + 4, (four)__builtin_msa_ilvl_w((words)r, (words)l));
#else
    STORE(a, __builtin_shufflevector(l, r, 0, 4, 1, 5));
    STORE(a + 4, __builtin_shufflevector(l, r, 2, 6, 3, 7));
#endif
}

#include "spatial.inc"

/* Validate the original floats before changing either the rate or the gain. */
static int read_taps(int fd, float *raw, unsigned n, unsigned *checksum) {
    if (read(fd, raw, 16 * n) != (int)(16 * n)) return 0;
    unsigned value = *checksum;
    for (unsigned i = 0; i < 4 * n; ++i) {
        if (!(__builtin_fabsf(raw[i]) <= 1)) return 0;
        unsigned bits;
        __builtin_memcpy(&bits, raw + i, sizeof bits);
        value = 33 * value + bits;
    }
    *checksum = value;
    return 1;
}

/* Only the fixed IEEE float WAVE files in the read-only firmware. */
static int load(struct surround *s, int fd, int rate, unsigned expected, bank *room, bank *early,
                unsigned frames) {
    unsigned header[14], recorded = s->spatial ? 48000 : (unsigned)rate;
    unsigned source_frames = frames, checksum = 0;
    if (read(fd, header, sizeof header) != sizeof header || memcmp(header, "RIFF", 4) ||
        memcmp(header + 2, "WAVEfmt ", 8) || header[4] != 16 || header[5] != 0x00040003 ||
        header[6] != recorded || header[8] != 0x00200010 || memcmp(header + 12, "data", 4) ||
        header[13] != frames * 16)
        return 0;
    if (header[1] != 48 + 16 * frames || header[7] != 16u * recorded ||
        memcmp(header + 9, "fact", 4) || header[10] != 4 || header[11] != frames)
        return 0;
    /* The histories are contiguous and empty until the first audio block. */
    float *source = 0, *kernel = 0;
    if (recorded != (unsigned)rate) {
        source = (void *)s->room.history;
        if (!read_taps(fd, source, frames, &checksum) || checksum != expected) return 0;
        kernel = source + 4 * frames;
        spatial_kernel(kernel);
        /* Short banks already have enough padding for either rate. */
        if (frames == room_frames(recorded)) frames = room_frames(rate);
    }
    /* The same recording has more samples to add up at 48 kHz, 0.74 dB louder. Match the
     * quieter 44.1 kHz. 6 dB below that, the limiter has next to nothing to do even in loud
     * songs. */
    unsigned length = frames;
    float gain = 0.5012f * 44100 / rate;
    while (frames) {
        int head = (s->factor > 1 || s->spatial) && early->count < SPLIT;
        bank *part = head ? early : room;
        unsigned block = head ? EARLY : BLOCK;
        unsigned bins = block / 4 + 1;
        unsigned n = frames < BLOCK ? frames : BLOCK;
        float *raw = s->samples;
        if (source)
            spatial_convert(source, kernel, raw, length - frames, n, source_frames);
        else if (!read_taps(fd, raw, n, &checksum))
            return 0;
        if (n < BLOCK) memset(raw + 4 * n, 0, 16 * (BLOCK - n));
        /* DSE X removes the delayed direct signal after recombining both sends. */
        if (head && !s->spatial) {
            unsigned i = 4 * direct_frame(rate);
            raw[i] -= 1 / gain;
            raw[i + 3] -= 1 / gain;
        }
        for (unsigned i = 0; i < n; i += block)
            response_fft(s, part->h + bins * part->count++, raw + 4 * i, block, gain);
        if (s->reflections && frames == room_frames(rate)) reflections(s, block, gain, rate);
        frames -= n;
    }
    return checksum == expected;
}

static void high_reset(struct surround *s, int base);
static unsigned high_bytes(unsigned factor, int spatial_room) {
    if (factor == 1) return 0;
    return sizeof(high_rate) +
           8 * (MAX_DELAY + HIGH_BLOCK + 2 + spatial_room * SPATIAL_DELAY * factor);
}

struct surround *room_prepare(int key) {
    int native = key / ROOM_COUNT, id = key % ROOM_COUNT;
    int rate = room_rate(native);
    if (!rate || native > rate * MAX_FACTOR) return 0;
    int field = id == ROOM_FIELD || id == ROOM_STUDIO;
    unsigned factor = native / rate, spatial_room = id == ROOM_SPATIAL || field;
    const room_file *file = &files[id][!spatial_room && rate == 48000];
    int fd = open(file->path, 0);
    if (fd < 0) return 0;
    /* One allocation. DSE X shares front coefficients with the rotation.
     * The side speakers need two short partitions and Zenith needs four
     * short and two long ones. All use the same transform workspace. */
    /* Field and Studio use one short partition for the front. Their
     * reflection bank covers five blocks, with the first split in four. */
    enum { LATERAL = 2 * SHORT_BINS, FIELD_BLOCKS = 5 };
    /* The 44.1 kHz converter stores the longer response and half the
     * resampling kernel in the empty histories during preparation. */
    _Static_assert(((1 + SPLIT) * SHORT_BINS + (FIELD_BLOCKS - 1) * BINS) * sizeof(pair) >=
                       (4 * FIELD_BLOCKS * BLOCK + LOBE + 1) * sizeof(float),
                   "Field resampling workspace");
    unsigned wet_blocks = field ? FIELD_BLOCKS - 1 : 2;
    unsigned wet_bins = SPLIT * SHORT_BINS + wet_blocks * BINS;
    unsigned split = factor > 1 || spatial_room;
    unsigned long_bins = ((room_frames(rate) + BLOCK - 1) / BLOCK - split) * BINS;
    if (field) long_bins = 0;
    unsigned bins = field ? SHORT_BINS : long_bins + split * SPLIT * SHORT_BINS;
    unsigned extra = id == ROOM_X ? (split ? (SPLIT - 1) * SHORT_BINS : BINS) : 0;
    unsigned high = high_bytes(factor, spatial_room);
    unsigned total = bins + spatial_room * wet_bins + (field || !spatial_room ? 0 : LATERAL);
    unsigned histories = total + (id == ROOM_SPATIAL ? bins : 0);
    struct surround *s =
        calloc(1, sizeof *s + high + spatial_room * sizeof(spatial) +
                      (total + 2 * extra) * sizeof(response) + histories * sizeof(pair));
    if (s) {
        s->key = key;
        s->factor = factor;
        spatial *x = (void *)((char *)s->high + high);
        if (spatial_room) {
            s->spatial = x;
            spatial_prepare(x, rate);
        }
        response *h = (void *)(x + spatial_room);
        pair *history = (void *)(h + total);
        if (extra) s->reflections = (void *)(history + total);
        prepare(s);
        s->room.h = h;
        s->room.history = history;
        s->early.h = h + long_bins;
        s->early.history = history + long_bins;
        unsigned frames = field ? EARLY : room_frames(spatial_room ? 48000 : rate);
        int ok = load(s, fd, rate, file->checksum, &s->room, &s->early, frames);
        close(fd);
        if (ok && spatial_room) {
            x->room.h = h + bins;
            x->room.history = history + bins;
            x->early.h = x->room.h + wet_blocks * BINS;
            x->early.history = x->room.history + wet_blocks * BINS;
            fd = open(file[1].path, 0);
            ok = fd >= 0 &&
                 load(s, fd, rate, file[1].checksum, &x->room, &x->early, (1 + wet_blocks) * BLOCK);
            if (fd >= 0) close(fd);
        }
        if (ok && id == ROOM_SPATIAL) {
            x->lateral.h = h + bins + wet_bins;
            x->lateral.history = history + bins + wet_bins;
            fd = open(file[2].path, 0);
            ok = fd >= 0 && load(s, fd, rate, file[2].checksum, &x->room, &x->lateral, 2 * EARLY);
            if (fd >= 0) close(fd);
            x->change_room.h = s->room.h;
            x->change_room.history = history + total;
            x->change_room.count = s->room.count;
            x->change_early.h = s->early.h;
            x->change_early.history = history + total + long_bins;
            x->change_early.count = s->early.count;
            x->change_room.input = x->change_early.input = x->stream.change;
            x->lateral.input = x->stream.lateral;
            x->room.extra = &x->change_room;
            x->early.extra = &x->change_early;
            x->change_early.extra = &x->lateral;
        }
        if (!ok) {
            free(s);
            return 0;
        }
        if (factor > 1) high_reset(s, rate);
    } else
        close(fd);
    return s;
}

static void clean(float *in, const float *a, unsigned n) {
    /* Clear NaNs and infinities before they can poison the whole response. */
    unsigned i = 0;
    for (; i + 4 <= 2 * n; i += 4) {
        words v = (words)LOAD(a + i);
        STORE(in + i, (four)(v & ((v & 0x7f800000) != 0x7f800000)));
    }
    for (; i < 2 * n; ++i) in[i] = __builtin_isfinite(a[i]) ? a[i] : 0;
}

static void clear(bank *b) {
    for (bank *p = b; p; p = p->extra) p->next = p->filled = 0;
    memset(b->overlap, 0, sizeof b->overlap);
}

/* Older partitions already have all their samples. Work on any range
 * of bins independently, in the same order for every bin. */
static void history_sum(const bank *b, pair *past, unsigned bins, unsigned first, unsigned count) {
    pair *sum = past + first;
    for (unsigned i = 0; i < count; ++i) {
        vector z = { 0 };
        pack(&sum[i].l, z);
        pack(&sum[i].r, z);
    }
    for (; b; b = b->extra) {
        unsigned j = b->next;
        for (unsigned k = 1; k <= b->filled; ++k) {
            j = j ? j - 1 : b->count - 1;
            accumulate(sum, sum, b->history + j * bins + first, b->h + k * bins + first, count);
        }
    }
}

static void advance_bank(bank *b) {
    if (++b->next == b->count) b->next = 0;
    if (b->filled + 1 < b->count) ++b->filled;
}

/* Keep both ears of each reflection. Give their difference twice the lift
 * of their sum, so the centre gains a room cue along with the sides. */
static inline void reflect_pair(pair *out, const pair *base, const pair *delta, float own,
                                float cross) {
    vector a = unpack(&base->l), b = unpack(&base->r);
    vector l = unpack(&delta->l), r = unpack(&delta->r);
    pack(&out->l, (vector){ a.re + own * l.re - cross * r.re, a.im + own * l.im - cross * r.im });
    pack(&out->r, (vector){ b.re + own * r.re - cross * l.re, b.im + own * r.im - cross * l.im });
}

/* Set each input block's reflection level once, even across short decoder
 * reads. At higher rates the kth short partition starts reading this input
 * at short block k. Until then it still needs the preceding block's gain.
 * Always start from the original response so roundoff cannot accumulate. */
static void reflect(struct surround *s, bank *b, unsigned bins) {
    unsigned k = bins == SHORT_BINS ? b->next : 0;
    if (s->factor > 1 && !k) return;
    unsigned index = k ? k - 1 : 0;
    float cut = s->air.cut, lift = s->air.lift;
    if (s->applied[index] == cut && s->lifted[index] == lift) return;
    s->applied[index] = cut;
    s->lifted[index] = lift;
    response *h = b->h + k * bins;
    const response *delta = s->reflections + 2 * index * bins;
    const response *base = delta + bins;
    float own = 1.5f * lift - cut, cross = .5f * lift;
    for (unsigned i = 0; i < bins; ++i) {
        reflect_pair(&h[i].left, &base[i].left, &delta[i].left, own, cross);
        reflect_pair(&h[i].right, &base[i].right, &delta[i].right, own, cross);
    }
}

/* Earlier blocks contribute the same sum to every part of this block. On a short
 * decoder read, redo just the current partition with its newly available samples.
 * Return exactly the requested frames, including the first and last of a track. */
static void convolve(struct surround *s, bank *b, const float *input, float *out, unsigned block,
                     unsigned at, unsigned n) {
    unsigned bins = block / 4 + 1;
    spatial *sp = s->spatial;
    bank *extra = sp ? b->extra : 0;
    /* spatial_block has already summed the upper bins of each long
     * bank. Field has a wet history even without the extra speakers. */
    pair *past = sp && b == &sp->room ? sp->pending : s->past;
    if (!at) {
        if (s->reflections) reflect(s, b, bins);
        history_sum(b, past, bins, 0, s->factor > 1 || sp ? SHORT_BINS : bins);
    }
    pair *p = b->history + b->next * bins;
    forward(s, input, p, 2 * block);
    accumulate(s->sum, past, p, b->h, bins);
    /* Only whole partitions from spatial_block have extra inputs. Sum
     * the early cues, the change to the front and Zenith before the
     * inverse so one linked envelope can attenuate all three together. */
    for (bank *a = extra; a; a = a->extra) {
        p = a->history + a->next * bins;
        forward(s, a->input + (input - sp->stream.side), p, 2 * block);
        accumulate(s->sum, s->sum, p, a->h, bins);
        advance_bank(a);
    }
    inverse(s, s->sum, 2 * block);
    unsigned i = 0;
    if (!(at % 4)) {
        for (; i + 4 <= n; i += 4) {
            unsigned k = (at + i) / 4;
            vector v = add(unpack(&s->work[k]), unpack(&b->overlap[k]));
            interleave(out + 2 * i, v.re, -v.im);
        }
    }
    for (; i < n; ++i) {
        unsigned k = at + i;
        const group *x = &s->work[k / 4], *q = &b->overlap[k / 4];
        out[2 * i] = x->re[k % 4] + q->re[k % 4];
        out[2 * i + 1] = -x->im[k % 4] - q->im[k % 4];
    }
    if (at + n < block) return;
    for (unsigned k = 0; k < block / 4; ++k) pack(&b->overlap[k], unpack(&s->work[k + block / 4]));
    advance_bank(b);
}

/* A time-panned instrument can look diffuse at zero lag. Check the delay
 * between the two peaks, up to about 5 ms either way.
 * Try the previous match first in case a peak has crossed a block boundary. */
enum { ROOM_LAG = EARLY / 2 };
static int matches(const float *x, int lag) {
    float l = 0, r = 0, c = 0;
    for (int i = ROOM_LAG; i < BLOCK - ROOM_LAG; i += 8) {
        float a = x[2 * i], b = x[2 * (i + lag) + 1];
        l += a * a, r += b * b, c += a * b;
    }
    return l > 1e-8f && r > 1e-8f && c * c > .88f * l * r;
}

static int delayed(ambience *a, const float *x) {
    if (matches(x, a->lag)) return 1;
    int l = ROOM_LAG;
    for (int i = ROOM_LAG + 1; i < BLOCK - ROOM_LAG; ++i)
        if (__builtin_fabsf(x[2 * i]) > __builtin_fabsf(x[2 * l])) l = i;
    int r = l - ROOM_LAG;
    for (int i = r + 1; i <= l + ROOM_LAG; ++i)
        if (__builtin_fabsf(x[2 * i + 1]) > __builtin_fabsf(x[2 * r + 1])) r = i;
    if (!matches(x, r - l)) return 0;
    a->lag = r - l;
    return 1;
}

/* Look for a foreground giving way to a sustained, less correlated decay.
 * Width alone would mistake a dry stereo mix for a live room. The normalised
 * determinant is zero for a single panned source, including opposite polarity. */
static void room_listen(ambience *a, const float *in) {
    const float *x = in;
    float energy = 0, mean = 0, least = 1, prev = 1, balance = 0, lr = 0;
    a->focus *= .96f;
    if (a->focus < .001f) a->focus = 0;
    for (unsigned w = 0; w < SPLIT; ++w) {
        four power = { 0 }, cross = { 0 };
        for (unsigned i = 0; i < EARLY; i += 8, x += 16) {
            /* Difference of two four-frame averages. Reject DC and deep bass. */
            four v = (LOAD(x) + LOAD(x + 4)) - (LOAD(x + 8) + LOAD(x + 12));
            v += __builtin_shufflevector(v, v, 2, 3, 0, 1);
            v = (four)((words)v & ((v > 1e-10f) | (v < -1e-10f)));
            power += v * v;
            cross += v * __builtin_shufflevector(v, v, 1, 0, 3, 2);
        }
        float e = power[0] + power[1];
        float spread = e > 1e-6f ? 4 * (power[0] * power[1] - cross[0] * cross[0]) / (e * e) : 0;
        energy += e;
        balance += __builtin_fabsf(power[0] - power[1]);
        lr += 2 * cross[0];
        mean += spread / SPLIT;
        if (spread < least) least = spread;
        /* Require a focused source across two slices. A single
         * nearly empty slice can look perfectly correlated. */
        float both = spread > prev ? spread : prev;
        if (e > 1e-6f && 1 - both > a->focus) a->focus = 1 - both;
        prev = e > 1e-6f ? spread : 1;
    }
    /* Both 43–46 ms windows must be diffuse, including their quietest
     * passages. Reject steady backing, sudden stops and simple delays. */
    if (mean > .78f && least > .55f && mean > 1.14f - a->focus) {
        if (energy < .70f * a->last && energy > .02f * a->last && !delayed(a, in))
            a->evidence += .20f * (1 - a->evidence);
        a->last = energy;
    } else
        a->last = 0;
    /* Follow repeated tails over several hundred ms, forget over seconds. */
    a->cut += .13f * (.30f * a->evidence - a->cut);
    a->evidence *= .976f;
    if (a->cut < 1e-5f) a->cut = a->evidence = 0;

    /* Smart Width lends a little depth to a changing stereo mix. Leave
     * steady tones, isolated pans and already wide or wet material alone.
     * The signed cross term also excludes opposite-polarity backing. */
    float target = 0;
    if (a->width && a->cut < .15f && mean > .12f && mean > least + .04f && lr > .20f * energy &&
        balance < .30f * energy && !delayed(a, in))
        target = (1 - a->cut / .15f) * .30f * a->width / (.10f + a->width);
    a->lift += .13f * (target - a->lift);
    if (!a->width || a->lift < .0001f) a->lift = 0;
}

static void spatial_block(struct surround *s, unsigned at) {
    spatial *x = s->spatial;
    spatial_stream *r = &x->stream;
    for (unsigned i = 0; i < EARLY; i += HOP) spatial_hop(s, at + i, i);
    convolve(s, &s->early, s->input + 2 * at, r->ready, EARLY, 0, EARLY);
    convolve(s, &x->early, r->side + 2 * at, r->wet_early, EARLY, 0, EARLY);
    int id = s->key % ROOM_COUNT;
    int field = id == ROOM_FIELD || id == ROOM_STUDIO;
    if (!field) mix_return(r, at);
    /* High-rate playback adds the delayed native signal after interpolation.
     * Remove the original, equally delayed room-rate signal exactly once. */
    const float *dry = r->signal + 2 * (DIRECT - x->direct);
    for (unsigned i = 0; i < 2 * EARLY; i += 4) {
        /* The Field and Studio fronts fit in the early partition. Their
         * reflections have a tail. DSE X also has a late front. */
        four v = LOAD(r->ready + i);
        if (field)
            v += LOAD(r->wet_early + i) + LOAD(r->wet_late + 2 * at + i);
        else
            v += LOAD(r->late + 2 * at + i);
        if (s->factor > 1) v -= LOAD(dry + i);
        STORE(r->ready + i, v);
    }
    memmove(r->signal, r->signal + 2 * EARLY, 8 * (DIRECT + PRE));
    /* The short transforms leave upper bins free. Spread the long history
     * over the first three reads to avoid a burst on the fourth. */
    if (at + EARLY < BLOCK) {
        if (s->room.count) history_sum(&s->room, s->past, BINS, SHORT_BINS + at / 4, EARLY / 4);
        history_sum(&x->room, x->pending, BINS, SHORT_BINS + at / 4, EARLY / 4);
    } else {
        if (s->room.count) convolve(s, &s->room, s->input, r->late, BLOCK, 0, BLOCK);
        convolve(s, &x->room, r->side, r->wet_late, BLOCK, 0, BLOCK);
    }
}

/* The high-rate player often supplies only ten milliseconds at a time. Divide the
 * first 2048 taps into short partitions. Everything later can wait until the whole
 * input block is ready. The short FFT leaves the upper part of past unused.
 * Prepare that part of the long history before the last short transform, so
 * it doesn't land on the same read as the pair of long FFTs. */
static void room(struct surround *s, const float *in, float *out, unsigned n) {
    unsigned at = s->have;
    s->have = (at + n) % BLOCK;
    if (s->spatial) {
        spatial_stream *r = &s->spatial->stream;
        while (n) {
            unsigned pos = at % EARLY, count = EARLY - pos;
            if (count > n) count = n;
            clean(r->signal + 2 * (DIRECT + PRE + pos), in, count);
            memcpy(out, r->ready + 2 * pos, 8 * count);
            at += count;
            if (!(at % EARLY)) spatial_block(s, at - EARLY);
            in += 2 * count, out += 2 * count, n -= count;
        }
        return;
    }
    if (!at && s->reflections && s->room.filled) room_listen(&s->air, s->input);
    if (!at && n < BLOCK) memset(s->input + 2 * n, 0, 8 * (BLOCK - n));
    clean(s->input + 2 * at, in, n);
    if (s->factor == 1) {
        convolve(s, &s->room, s->input, out, BLOCK, at, n);
        return;
    }
    for (unsigned i = 0; i < n;) {
        unsigned pos = (at + i) % EARLY, m = EARLY - pos;
        if (m > n - i) m = n - i;
        if (!pos && at + i == BLOCK / 2)
            history_sum(&s->room, s->past, BINS, SHORT_BINS, BINS - SHORT_BINS);
        convolve(s, &s->early, s->input + 2 * (at + i - pos), out + 2 * i, EARLY, pos, m);
        i += m;
    }
    float *v = s->high->late + 2 * at;
    unsigned i = 0;
    for (; i + 4 <= 2 * n; i += 4) STORE(out + i, LOAD(out + i) + LOAD(v + i));
    for (; i < 2 * n; ++i) out[i] += v[i];
    if (!s->have) convolve(s, &s->room, s->input, s->high->late, BLOCK, 0, BLOCK);
}

/* Work from the outside in. Reuse each symmetric tap across 32 stereo frames.
 * The arrays have room for a partial last group, whose unused outputs are ignored. */
static void interpolate(const float *coeff, unsigned wing, const float *restrict x,
                        float *restrict y, unsigned n) {
    const float *end = x + 4 * wing;
    for (unsigned i = 0; i < 2 * n; i += 2 * BATCH) {
        four sum[BATCH / 2] = { 0 };
        for (unsigned j = 0; j < wing; ++j) {
            const float *a = x + i + 2 * j, *b = end + i - 2 * j - 2;
            four tap = (four){ 0 } + coeff[j];
            for (unsigned k = 0; k < BATCH / 2; ++k)
                sum[k] += (LOAD(a + 4 * k) + LOAD(b + 4 * k)) * tap;
        }
        for (unsigned k = 0; k < BATCH / 2; ++k) STORE(y + i + 4 * k, sum[k]);
    }
}

/* Each pair ends on the sample we retain. Separating the phases means the centre
 * tap is a single lookup. The input buffers allow a final padded pair. */
static float *reduce_rate(halfband *restrict f, const float *restrict x, unsigned n) {
    unsigned k = f->k;
    float *lo = f->low + 4 * k;
    for (unsigned i = 0; i < n; i += 2) {
        four u = LOAD(x + 4 * i), v = LOAD(x + 4 * i + 4);
        STORE(f->odd + 4 * k + 2 * i, __builtin_shufflevector(u, v, 0, 1, 4, 5));
        STORE(f->even + 2 * k + 2 * i, __builtin_shufflevector(u, v, 2, 3, 6, 7));
    }
    interpolate(f->coeff, k, f->odd + 2, lo, n);
    for (unsigned i = 0; i < n; i += 2)
        STORE(lo + 2 * i, (LOAD(f->even + 2 * i) + LOAD(lo + 2 * i)) * 0.5f);
    memmove(f->odd, f->odd + 2 * n, 16 * k);
    memmove(f->even, f->even + 2 * n, 8 * k);
    return lo;
}

/* The even frame passes through the centre tap, the odd one is interpolated. */
static void expand(const float *coeff, unsigned k, const float *low, float *v, float *x,
                   unsigned n) {
    interpolate(coeff, k, low + 2, v, n);
    for (unsigned i = 0; i < n; i += 2) {
        four even = LOAD(low + 2 * (i + k)), odd = LOAD(v + 2 * i);
        STORE(x + 4 * i, __builtin_shufflevector(even, odd, 0, 1, 4, 5));
        STORE(x + 4 * i + 4, __builtin_shufflevector(even, odd, 2, 3, 6, 7));
    }
}

static void expand_rate(halfband *restrict f, float *restrict x, unsigned n) {
    expand(f->coeff, f->k, f->low, f->odd + 4 * f->k, x, n);
    memmove(f->low, f->low + 2 * n, 16 * f->k);
}

static void high_reset(struct surround *s, int base) {
    high_rate *h = s->high;
    if (h->levels) memset(h, 0, high_bytes(s->factor, !!s->spatial));
    h->dry = (void *)(h + 1);
    clear(&s->early);
    const float *filters[] = { base == 48000 ? half_96 : half_88, half_176, half_352 };
    const unsigned lengths[] = { base == 48000 ? sizeof half_96 : sizeof half_88, sizeof half_176,
                                 sizeof half_352 };
    h->delay = direct_frame(base) + (s->spatial ? SPATIAL_DELAY : 0);
    for (unsigned m = 1; m < s->factor; m *= 2) {
        unsigned i = h->levels++;
        halfband *f = &h->filter[i];
        f->k = lengths[i] / sizeof(float);
        f->coeff = filters[i];
        /* Each filter delays by 2*k frames including the phase alignment. */
        h->delay = 2 * h->delay + 4 * f->k;
    }
}

/* One room sample returns factor frames. Keep up to factor-1 for the next call,
 * so an odd decoder read neither drops samples nor moves the filter phase. */
static void high_run(struct surround *s, const float *a, unsigned n) {
    high_rate *h = s->high;
    float *in = h->dry + 2 * h->delay;
    clean(in, a, n);
    if (n > h->pending) {
        unsigned count = (n - h->pending + s->factor - 1) / s->factor;
        /* End the first group at the next frame due. The dry delay holds the prefix. */
        float *p = in + 2 * (h->pending + 1) - 2 * s->factor;
        for (unsigned i = h->levels; i--;) p = reduce_rate(&h->filter[i], p, count << i);
        room(s, p, p, count);
        for (unsigned i = 0; i < h->levels; ++i) {
            float *out = s->samples + 2 * h->pending;
            if (i + 1 < LEVELS && i + 1 < h->levels) {
                halfband *next = &h->filter[i + 1];
                out = next->low + 4 * next->k;
            }
            expand_rate(&h->filter[i], out, count << i);
        }
        h->pending += count * s->factor;
    }
    h->pending -= n;
}

/* Keep the vectors local. The 32-bit host tests have no SSE calling convention. */
#ifdef __mips_msa
#define MAX4(x, y) __builtin_msa_fmax_w((x), (y))
#else
#define MAX4(x, y)                                                                                 \
    ({                                                                                             \
        four a_ = (x), b_ = (y);                                                                   \
        words mask_ = a_ > b_;                                                                     \
        (four)((mask_ & (words)a_) | (~mask_ & (words)b_));                                        \
    })
#endif
#define MAGNITUDE(x) ((four)((words)(x) & 0x7fffffff))

/* Skip the FIRs only if every phase fits. Subtract the straight line between
 * samples from each phase (including the slope adjustment) and sum the taps
 * cumulatively twice. Their absolute sum is under .58, so the error is at most
 * .58 times the largest second difference. The two alternating averages
 * each contain one first difference at half gain, allowing another .25. */
static int quiet_block(true_peak *p) {
    const float *x = p->audio;
    /* Consecutive checks share four batches. Finish the last two frames
     * of the previous batch now that their right neighbour is known. */
    enum { LAST = PEAK_DELAY / BATCH - 1 };
    const float *end = x + 2 * (PEAK_DELAY - 1);
    four tail = LOAD(end);
    four level = MAX4(LOAD(p->bound[LAST].level), MAGNITUDE(tail));
    four change =
        MAX4(LOAD(p->bound[LAST].curve), MAGNITUDE(2 * tail - LOAD(end - 2) - LOAD(end + 2)));
    four top = level, curve = change;
    for (int j = LAST - 1; j >= 0; --j) {
        four a = LOAD(p->bound[j].level), b = LOAD(p->bound[j].curve);
        STORE(p->bound[j].level, level);
        STORE(p->bound[j].curve, change);
        level = a;
        change = b;
        top = MAX4(top, level);
        curve = MAX4(curve, change);
    }
    level = change = (four){ 0 };
    for (unsigned i = 2 * (PEAK_DELAY + 1); i < 2 * (PEAK_DELAY + BATCH) - 2; i += 4) {
        four v = LOAD(x + i);
        level = MAX4(level, MAGNITUDE(v));
        change = MAX4(change, MAGNITUDE(2 * v - LOAD(x + i - 2) - LOAD(x + i + 2)));
    }
    STORE(p->bound[LAST].level, level);
    STORE(p->bound[LAST].curve, change);
    top = MAX4(top, level);
    curve = MAX4(curve, change);
    top = MAX4(top, __builtin_shufflevector(top, top, 2, 3, 0, 1));
    curve = MAX4(curve, __builtin_shufflevector(curve, curve, 2, 3, 0, 1));
    four bound = top + .85f * curve;
    return bound[0] < .89f && bound[1] < .89f;
}

/* DSE Pro uses the room's three 2:1 filters to measure at 8x the source rate.
 * Keep two more phases for the slope across a batch boundary. */
static void oversample(true_peak *p, const float *x, float *hi) {
    float tmp[8 * BATCH];
    STORE(hi, LOAD(p->prev));
    expand(half_88, WING, x, tmp, p->twice + 4 * WING2, BATCH);
    expand(half_176, WING2, p->twice, tmp, p->quad + 4 * WING4, 2 * BATCH);
    expand(half_352, WING4, p->quad, tmp, hi + 4, 4 * BATCH);
    STORE(p->prev, LOAD(hi + 16 * BATCH));
    memmove(p->twice, p->twice + 4 * BATCH, 16 * WING2);
    memmove(p->quad, p->quad + 8 * BATCH, 16 * WING4);
}

static float measure_peak(true_peak *p) {
    if (quiet_block(p)) {
        p->cold = 1;
        return 0;
    }
    float hi[16 * BATCH + 4];
    const float *x = p->audio + 2 * (PEAK_DELAY - 2 * WING);
    /* One previous batch supplies all the 2x and 4x history. */
    if (p->cold) oversample(p, x - 2 * BATCH, hi);
    p->cold = 0;
    oversample(p, x, hi);
    /* Reconstruction filters disagree most near Nyquist. Estimate the local
     * amplitude there with two 24-frame averages of the alternating signal.
     * Include half a batch to either side for the wider interpolation wings. */
    enum { SPAN = 24, STEPS = 1 + 2 * BATCH / 8 };
    const float *a = p->audio + 2 * (PEAK_DELAY - PEAK_LAG - BATCH / 2);
    /* Share each triangular weight across all nine windows. Keep the
     * centre tap first, followed by the outermost pair moving inwards. */
    four sum[STEPS], edge = { 0 };
    for (int j = 0; j < STEPS; ++j) sum[j] = -SPAN * LOAD(a + 16 * j);
    for (int i = 0; i < SPAN - 1; ++i) {
        float w = i & 1 ? -i - 1 : i + 1;
        int dist = 2 * (SPAN - 1 - i);
        for (int j = 0; j < STEPS; ++j) {
            const float *centre = a + 16 * j;
            sum[j] += w * (LOAD(centre - dist) + LOAD(centre + dist));
        }
    }
    for (int j = 0; j < STEPS; ++j) edge = MAX4(edge, MAGNITUDE(sum[j]));
    four top = { 0 };
    /* Allow for that uncertainty between samples, up to 15%. The weights
     * are sin(pi * phase / 8), starting one phase after a native sample. */
    static const float weight[4][4] = { { .382683f, .382683f, .707107f, .707107f },
                                        { .92388f, .92388f, 1, 1 },
                                        { .92388f, .92388f, .707107f, .707107f },
                                        { .382683f, .382683f, 0, 0 } };
    four reserve = edge * (1.0f / (SPAN * SPAN));
#ifdef __clang__
#pragma clang loop unroll_count(4)
#endif
    for (unsigned i = 2; i < 16 * BATCH + 2; i += 4) {
        four level = MAGNITUDE(LOAD(hi + i));
        /* At a local maximum a quadratic fit adds at most 1/8 of the
         * difference between neighbours. Round up slightly for sinusoids. */
        four slope = MAGNITUDE(LOAD(hi + i - 2) - LOAD(hi + i + 2));
        four add = reserve * LOAD(weight[i / 4 % 4]);
        four allowed = level * .15f;
        add = -MAX4(-add, -allowed);
        top = MAX4(top, level + .13f * slope + add);
    }
    float peak = 0;
    for (int j = 0; j < 4; ++j)
        if (top[j] > peak) peak = top[j];
    return peak;
}

static void next_peak(true_peak *p, int fade) {
    float peak = measure_peak(p);
    if (peak < x_ceiling) peak = x_ceiling;
    memmove(p->audio, p->audio + 2 * BATCH, 8 * PEAK_DELAY);
    /* Hold through bass cycles before the common 100 ms release.
     * Track the next highest peak too, so a quieter sustained note
     * can take over without a dip at a zero crossing. */
    p->from = p->goal;
    if (peak > p->recent) p->recent = peak;
    if (peak >= p->goal || p->hold <= 0) {
        p->goal = p->recent;
        p->recent = 0;
        p->hold = fade * 5 / 2;
    } else
        p->hold -= BATCH;
}

static inline float preview_at(const true_peak *p, unsigned i) {
    return p->from + (p->goal - p->from) * ((float)(i + 1) / BATCH);
}

/* Queue the mixed ears together. The detector lags by 48 + 9/2 + 5/4 frames.
 * 128 frames leave a full batch to lower the gain before its earliest peak,
 * even on single-frame reads. */
static float anticipate(true_peak *p, float *a, int wet, int fade) {
    unsigned i = p->at;
    if (!i) next_peak(p, fade);
    p->audio[2 * (PEAK_DELAY + i)] = a[0];
    p->audio[2 * (PEAK_DELAY + i) + 1] = a[1];
    /* Ease between the two timings while X fades in or out. The first
     * delayed frame must already have arrived when the slide starts. */
    float *old = p->audio + 2 * i;
    float preview = preview_at(p, i);
    int quarter = fade / 4;
    if (wet >= PEAK_DELAY + quarter) {
        a[0] = old[0];
        a[1] = old[1];
    } else if (wet > PEAK_DELAY) {
        float w = (float)(wet - PEAK_DELAY) / quarter;
        a[0] += (old[0] - a[0]) * w;
        a[1] += (old[1] - a[1]) * w;
        preview *= w;
    } else
        preview = 0; /* release the held gain before the last dry frame */
    p->at = (i + 1) % BATCH;
    return preview;
}

static inline int above_limit(four l, four r, float ceiling) {
    words above = (l > ceiling) | (r > ceiling) | (l < -ceiling) | (r < -ceiling);
#ifdef __mips_msa
    typedef unsigned char bytes __attribute__((vector_size(16)));
    return __builtin_msa_bnz_v((bytes)above);
#else
    return above[0] | above[1] | above[2] | above[3];
#endif
}

/* A settled batch often has one held peak. If it covers both ears and
 * needs no release, the linked gain is identical for all 32 frames. */
static void limit_batch(struct surround *s, xfeed_dsp *d, stereo_output *out, float *a,
                        unsigned start, int fade) {
    true_peak *p = &s->detector;
    next_peak(p, fade);
    four top = { 0 };
    for (unsigned i = 0; i < 2 * BATCH; i += 4) {
        four v = LOAD(s->samples + 2 * start + i);
        if (s->factor > 1) v += LOAD(s->high->dry + 2 * start + i);
        STORE(p->audio + 2 * PEAK_DELAY + i, v);
        top = MAX4(top, MAGNITUDE(LOAD(p->audio + i)));
    }
    float demand = p->goal * ((1 - out->cut) / x_ceiling);
    if (p->from == p->goal && (!d->peak || demand - 1 >= d->peak) &&
        !above_limit(top, top, p->goal)) {
        float gain =
            p->goal <= x_ceiling && !d->peak ? 1 : peak_gain(&d->peak, demand, d->release, 0);
        for (unsigned i = 0; i < 2 * BATCH; i += 4) STORE(a + i, LOAD(p->audio + i) * gain);
    } else {
        for (unsigned i = 0; i < BATCH; ++i) {
            float preview = preview_at(p, i);
            a[0] = p->audio[2 * i];
            a[1] = p->audio[2 * i + 1];
            stereo_limit(d, out, a, 0, 0, 0, x_ceiling, preview);
            a += 2;
        }
    }
}

static unsigned arrival(const struct surround *s, int rate) {
    if (s->factor > 1) return s->high->delay;
    return direct_frame(rate) + (s->spatial ? SPATIAL_DELAY : 0);
}

static void reset_room(struct surround *s, int rate, int live) {
    s->wet = live ? 0 : rate / 50;
    if (s->key % ROOM_COUNT != ROOM_CLASSIC) {
        s->detector = (true_peak){ .goal = x_ceiling };
        s->guard = (attack_guard){ 0 };
        s->air = (ambience){ 0 };
    }
    /* Each echo would repeat a mid-wave cut as a tick. Ease in the room's
     * own input over the first quarter of a live switch. */
    s->soft = live ? rate / 200 : 0;
    if (s->spatial) {
        if (live) s->wet = -(int)arrival(s, rate) - s->soft;
        memset(&s->spatial->stream, 0, sizeof s->spatial->stream);
        s->spatial->stream.skip = PRE / HOP;
        clear(&s->early);
        clear(&s->spatial->early);
        clear(&s->spatial->room);
    }
    /* The loader has already initialized both banks and the resampler. */
    if (!s->have && s->room.count && !s->room.filled) return;
    clear(&s->room);
    s->have = 0;
    if (s->factor > 1) high_reset(s, rate / (int)s->factor);
}

static unsigned available(const struct surround *s) {
    unsigned n = BLOCK - s->have;
    if (s->factor > 1) {
        n = n * s->factor + s->high->pending;
        if (n > HIGH_BLOCK) n = HIGH_BLOCK;
    }
    return n;
}

static void render(struct surround *s, const float *in, unsigned n, int fade) {
    if (s->soft) {
        int quarter = fade / 4;
        /* A spatial hop can reuse the FFT workspace before this read ends. */
        float *b =
            memcpy(s->spatial && s->factor == 1 ? (void *)s->samples : (void *)s->work, in, 8 * n);
        for (unsigned i = 0; i < n && s->soft; ++i) {
            float gain = 1 - (float)s->soft-- / quarter;
            b[2 * i] *= gain, b[2 * i + 1] *= gain;
        }
        in = b;
    }
    if (s->factor > 1)
        high_run(s, in, n);
    else
        room(s, in, s->samples, n);
}

static void consume(struct surround *s, unsigned n) {
    if (s->factor == 1) return;
    high_rate *h = s->high;
    memmove(h->dry, h->dry + 2 * n, 8 * h->delay);
    if (h->pending) memmove(s->samples, s->samples + 2 * n, 8 * h->pending);
}

static void replace_room(stereo_dsp *d, struct surround *s) {
    room_retire(d->room);
    d->room = s;
    d->incoming = 0;
    d->through_dry = 0;
}

/* Finish a handover before preparing another. Until publication the old room
 * keeps playing, including when a read or allocation failed. A seek or a held
 * Crossfade tail resets the chosen history, never a half-finished blend. */
static void select_room(stereo_dsp *d, int on, int fade) {
    int key = room_key(d->feed.rate, d->selection);
    if (!d->started && d->incoming) {
        if (on && d->incoming->key == key)
            replace_room(d, d->incoming);
        else {
            room_retire(d->incoming);
            d->incoming = 0;
            d->through_dry = 0;
        }
    }
    if (!on || d->incoming) return;
    if (d->room && key == d->room->key) {
        if (d->request) room_cancel(d);
        return;
    }
    if (key != d->request) {
        d->request = key;
        d->timed = d->cost = 0;
    }
    int wait = d->room && (d->timed < (unsigned)fade || d->room->wet < fade);
    struct surround *s = room_request(key, wait);
    if (!s) return;
    if (s->key != key) {
        room_retire(s);
        return;
    }
    /* A quick A-B-A can satisfy the last request with the first A. */
    room_cancel(d);
    reset_room(s, d->feed.rate, 1);
    if (!d->room) {
        d->room = s;
        return;
    }
    /* Measure one room on this player while the loader works. If it already
     * needs over 35% of the audio duration, leave headroom for the decoder
     * and the other effects by using the two existing 20 ms dry ramps. */
    d->incoming = s;
    /* Run only one room at a time when either uses spectral analysis. */
    d->through_dry =
        s->spatial || d->room->spatial || d->cost * d->feed.rate > 350000000LL * d->timed;
    if (d->through_dry) {
        /* Keep dry playback down until the incoming direct sound is ready. */
        if (!s->spatial) s->wet = -1; /* the first frame is fully dry */
        d->hold = fade - 1 - s->wet;
    } else {
        /* Prime through the direct arrival before giving the new room weight. */
        s->wet = -(int)arrival(s, d->feed.rate) - s->soft;
    }
}

/* One millisecond past the near peak lets the final direct pulse reach
 * both ears. Leave the room decay behind. */
static unsigned end_delay(const struct surround *s, int rate) {
    if (!s || s->key % ROOM_COUNT == ROOM_CLASSIC) return 0;
    unsigned attack = s->spatial ? 0 : 2 * ATTACK_AHEAD * s->factor;
    return attack + arrival(s, rate) + PEAK_DELAY + rate / 1000;
}
unsigned room_delay(const stereo_dsp *d) {
    unsigned a = end_delay(d->room, d->feed.rate), b = end_delay(d->incoming, d->feed.rate);
    return a > b ? a : b;
}

/* Poll once before choosing the input controls. Only hand them to the spatial renderer
 * when its filters are ready. A pending or failed load keeps the old path. */
int room_controls(stereo_dsp *d, int on, float width, float dynamics) {
    select_room(d, on, d->feed.rate / 50);
    struct surround *s = d->incoming ? d->incoming : d->room;
    if (!on || !s || !s->spatial) return 0;
    s->spatial->width = width;
    s->spatial->dynamics = dynamics;
    return 1;
}

attack_guard *room_begin(stereo_dsp *d, int on) {
    int fade = d->feed.rate / 50;
    struct surround *s = d->room;
    if (!s) return 0;
    if (!d->started) {
        if (!on) {
            replace_room(d, 0);
            return 0;
        }
        reset_room(s, d->feed.rate, 0);
    }
    struct surround *x = s->key % ROOM_COUNT == ROOM_X ? s : d->incoming;
    if (!x || x->key % ROOM_COUNT != ROOM_X) return 0;
    x->air.width = d->selection != ROOM_CLASSIC ? d->history.smart.to : 0;
    attack_guard *g = &x->guard;
    if (on && !d->incoming && s->wet == fade) {
        g->fade = 0;
        return g;
    }
    /* The input delay runs a read ahead of surround_run. Follow the same
     * wet frames as anticipate, even if X retires halfway through the read.
     * A room handover can run opposite to a slide to or from Off. */
    g->fade = fade;
    g->scale = 1.0f / fade;
    g->rise = on ? s->wet : fade;
    g->fall = on ? -1 : s->wet;
    if (d->through_dry) {
        if (x == s)
            g->fall = s->wet;
        else
            g->rise = -s->wet; /* X starts after the last dry frame */
    } else if (d->incoming) {
        if (x == s) {
            int left = fade - d->incoming->wet;
            if (on || left < g->fall) g->fall = left;
        } else if (x->wet < g->rise)
            g->rise = x->wet;
    }
    return g;
}

/* Take the wet and dry signals from the same input. During the 20 ms switch the dry
 * path can be Crossfeed, but its output never goes through the room or vice versa. */
unsigned surround_run(stereo_dsp *d, float *a, unsigned frames, int level, stereo_output *out) {
    int on = level == FEED_SURROUND, fade = d->feed.rate / 50;
    struct surround *s = d->room;
    int timing = d->request && d->timed < (unsigned)fade;
    long long before = timing ? now_ns() : 0;
    /* Only a slide to or from Off can pass an existing input overload. Track
     * that slide across both effects, even if a switch reverses halfway. */
    float active = d->started ? d->feed.mix : 1;
    unsigned used = 0;
    while (frames) {
        int toward = on;
        if (d->through_dry) toward = 0;
        /* Return the first fully dry frame to Crossfeed or Smart Width. */
        if (!toward && s->wet <= 1) {
            if (on) {
                replace_room(d, d->incoming);
                s = d->room;
                continue;
            }
            room_retire(d->incoming);
            replace_room(d, 0);
            if (!d->feed.on) active = 0;
            break;
        }
        high_rate *h = s->factor > 1 ? s->high : 0;
        unsigned n = available(s);
        if (n > frames) n = frames;
        if (!toward && n >= (unsigned)s->wet) n = s->wet - 1;
        int settled = toward && s->wet == fade;
        struct surround *next = d->through_dry ? 0 : d->incoming;
        struct surround *xroom = s->key % ROOM_COUNT != ROOM_CLASSIC ? s : next;
        float ceiling = xroom ? x_ceiling : 1;
        if (next) {
            unsigned left = fade - next->wet;
            if (n > left) n = left;
            if (n > available(next)) n = available(next);
            render(next, a, n, fade);
            settled = 0;
        }
        render(s, a, n, fade);
        unsigned i = 0;
        int batch = settled && xroom && active == 1 && !d->feed.on && !out->dry && !out->left;
        if (settled && !xroom && !d->feed.peak && !d->feed.on && !out->dry) {
            for (; i + 4 <= n; i += 4, a += 8) {
                four u = LOAD(s->samples + 2 * i), v = LOAD(s->samples + 2 * i + 4);
                if (h) {
                    u += LOAD(h->dry + 2 * i);
                    v += LOAD(h->dry + 2 * i + 4);
                }
                if (above_limit(u, v, ceiling)) break;
                STORE(a, u);
                STORE(a + 4, v);
            }
        }
        while (i < n) {
            if (batch && !s->detector.at && n - i >= BATCH) {
                limit_batch(s, &d->feed, out, a, i, fade);
                i += BATCH;
                a += 2 * BATCH;
                continue;
            }
            float l = s->samples[2 * i], r = s->samples[2 * i + 1];
            if (h) {
                l += h->dry[2 * i];
                r += h->dry[2 * i + 1];
            }
            /* Ease down by 4 dB halfway between the two wet returns.
             * Limit their sum only once. */
            if (next && ++next->wet > 0) {
                float u = next->samples[2 * i], v = next->samples[2 * i + 1];
                if (h) {
                    u += next->high->dry[2 * i];
                    v += next->high->dry[2 * i + 1];
                }
                float mix = (float)next->wet / fade;
                float gain = 1 - 1.5f * mix * (1 - mix);
                l = (l + (u - l) * mix) * gain;
                r = (r + (v - r) * mix) * gain;
            }
            float x = __builtin_fabsf(a[0]), y = __builtin_fabsf(a[1]);
            float dry = x > y ? x : y;
            if (d->feed.on || (!on && level)) xfeed_run(&d->feed, a, 1, on ? 0 : level, 0);
            if (toward && s->wet == fade) {
                a[0] = l, a[1] = r;
            } else {
                s->wet += toward ? 1 : -1;
                float mix = s->wet > 0 ? (float)s->wet / fade : 0;
                if (!__builtin_isfinite(a[0])) a[0] = 0;
                if (!__builtin_isfinite(a[1])) a[1] = 0;
                a[0] += (l - a[0]) * mix;
                a[1] += (r - a[1]) * mix;
            }
            int left = s->wet > d->feed.ramp ? s->wet : d->feed.ramp;
            if (active != !!level) active += (!!level - active) / (1 + (on ? fade - s->wet : left));
            float preview = 0;
            if (xroom) {
                int wet = s->wet;
                if (next) {
                    int w = xroom == next ? next->wet : fade - next->wet;
                    if (w < wet) wet = w;
                }
                preview = anticipate(&xroom->detector, a, wet, fade);
            }
            stereo_limit(&d->feed, out, a, dry, 1 - active, level ? 0 : left, ceiling, preview);
            ++i;
            a += 2;
        }
        frames -= n;
        used += n;
        consume(s, n);
        if (next) {
            consume(next, n);
            if (next->wet == fade) {
                next->wet = s->wet; /* Surround itself may be sliding off */
                replace_room(d, next);
                s = next;
            }
        }
    }
    if (timing) {
        d->timed += used;
        d->cost += now_ns() - before;
    }
    d->feed.mix = active;
    return used;
}
