/* Night Listening (docs/internals.md#night-listening): quiet passages are lifted towards the loud
 * ones, which stay as they are, so a solo is heard at a volume where the orchestra doesn't wake the
 * house. Nothing is turned down, so what can't be filtered (DSD, a station, a source app) is never
 * suddenly louder than a song that was.
 *
 * Under NL_KNEE the lift is 2:1 (half of what is missing), up to the level's most. One gain goes to
 * every channel, so the stereo image stays. It is worked out once a step, about 1.4 ms, and slides
 * between steps. No sample is lifted past NL_LOUD, so a sudden hit after a quiet passage is no
 * louder than it was. The peaks of a whole block are known before it plays, so the gain comes down
 * ahead of one; only a peak in a block's first step, which can't be seen coming, is limited.
 *
 * Built into hciplayer's payload with peq_player.c (tools/peq.py), whose play() runs it; demo
 * writes the level, see crossfade.c's night_listening_sync. */
#include "peq.h"

#define NL_KNEE 0.01     /* -20 dBFS as mean square: what is louder is left alone */
#define NL_QUIET 3.16e-7 /* -65 dBFS: under it the lift holds; a fade's end and hiss don't rise */
#define NL_HEAR_S 0.05   /* the level is heard over this long, or bass would ripple the gain */
#define NL_ONSET_S 0.01  /* but a louder passage this fast */
#define NL_DOWN_S 0.01   /* the lift goes */
#define NL_UP_S 1.5      /* and comes back */
#define NL_PEAK_S 0.2    /* what one sharp peak took comes back */
#define NL_OFF_S 0.05    /* a lower level, or Off */
#define NL_SLOPE 1.19f   /* 1.5 dB: the most a step comes down ahead of a peak */
#define NL_LOUD 0.31623f /* -10 dBFS: no peak is lifted past it, nor one over it at all */
#define NL_STEPS 128     /* steps looked at together: 8192 frames at 44.1 kHz */

/* The most each level lifts: Off, Low 6 dB, High 12 dB. */
static const float most[NL_LEVELS] = { 1, 1.99526f, 3.98107f };

/* The lift for the mean square the listener's volume hasn't touched. */
static double lift_for(double heard, int level) {
    if (!level || heard >= NL_KNEE) return 1;
    double lift = pow(heard / NL_KNEE, -0.25); /* a fourth root of a power: 2:1 */
    return lift > most[level] ? most[level] : lift;
}

/* One step's level into d, m frames of a; returns the highest gain its peak allows. A sample that
 * isn't a number, or is past any sound, goes to 0. */
static float listen(night_dsp *d, float *a, unsigned m, int nch, int level, double part,
                    float before) {
    float peak = 0;
    double sum = 0;
    for (float *end = a + m * nch; a < end; ++a) {
        float x = __builtin_fabsf(*a);
        if (!(x < 1e6f)) x = *a = 0;
        if (x > peak) peak = x;
        sum += x * x;
    }
    if (before > 0) {
        peak /= before;
        /* two channels' worth, so a surround file's silent ones don't make it quieter */
        double now = sum / (m * (nch > 1 ? 2 : 1)) / (before * before);
        double t = part / (now > d->heard ? NL_ONSET_S : NL_HEAR_S);
        d->heard += (now - d->heard) * (t / (1 + t));
        if (d->heard < 1e-12) d->heard = 1e-12;
        double want = lift_for(d->heard, level);
        if (want < d->lift)
            t = part / (d->lift > most[level] ? NL_OFF_S : NL_DOWN_S);
        else
            t = d->heard > NL_QUIET ? part / NL_UP_S : 0;
        d->lift += (float)((want - d->lift) * (t / (1 + t)));
    }
    float cap = most[NL_LEVELS - 1];
    if (peak * cap > NL_LOUD) cap = peak < NL_LOUD ? NL_LOUD / peak : 1;
    double t = part / NL_PEAK_S;
    d->room += (float)((most[NL_LEVELS - 1] - d->room) * (t / (1 + t)));
    if (d->room > cap) d->room = cap;
    return cap;
}

/* One block at the level asked (0 Off, 1 Low, 2 High). before is the gain a volume filter ahead of
 * this one has put on it (1 with none), 0 for silence: the level and peaks are judged without it,
 * or a volume turned down would be lifted as a quiet passage is. Playback loop, from play() in
 * peq_player.c. */
void night_run(night_dsp *d, float *a, unsigned frames, int nch, int rate, int level,
               float before) {
    if (!a || nch < 1 || rate < 1) return;
    if (level < 0 || level >= NL_LEVELS) level = 0;
    if (!d->on) {
        if (!level) return; /* Off and settled: bit-exact */
        d->heard = NL_KNEE, d->lift = d->gain = 1, d->on = 1;
        d->room = most[NL_LEVELS - 1];
    }
    float loud = before > 0 ? NL_LOUD * before : NL_LOUD;
    unsigned step = 8;
    while (step * 750 < (unsigned)rate) step *= 2; /* 64 at 44.1 and 48 kHz, 256 at 192 */
    while (frames) {
        float gain[NL_STEPS + 1], cap[NL_STEPS];
        unsigned n = frames < step * NL_STEPS ? frames : step * NL_STEPS, k = 0;
        gain[0] = d->gain;
        for (unsigned at = 0; at < n; at += step, ++k) {
            unsigned m = n - at < step ? n - at : step;
            cap[k] = listen(d, a + at * nch, m, nch, level, (double)m / rate, before);
            gain[k + 1] = d->lift < d->room ? d->lift : d->room;
        }
        for (unsigned i = k; i; --i) { /* gain[i] is between steps i - 1 and i: under both caps */
            float top = cap[i - 1];
            if (i < k && cap[i] < top) top = cap[i];
            if (i < k && gain[i + 1] * NL_SLOPE < top) top = gain[i + 1] * NL_SLOPE;
            if (gain[i] > top) gain[i] = top;
        }
        int limit = gain[0] > cap[0];
        for (unsigned i = 0; i < k; ++i, limit = 0) {
            unsigned m = n < step ? n : step;
            float g = gain[i], slide = (gain[i + 1] - g) / m;
            for (float *end = a + m * nch; a < end;) {
                g += slide;
                for (int c = 0; c < nch; ++c, ++a) {
                    float x = *a * g;
                    if (limit && (x > loud || x < -loud)) {
                        float top = __builtin_fabsf(*a);
                        if (top < loud) top = loud;
                        x = x > top ? top : x < -top ? -top : x;
                    }
                    *a = x;
                }
            }
            n -= m, frames -= m;
        }
        d->gain = gain[k];
    }
    if (!level && d->gain < 1.0005f) d->on = 0;
}
