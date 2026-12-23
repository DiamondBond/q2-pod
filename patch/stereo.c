/* The stereo stage in hciplayer, after EQ, Mono Audio and Swap L/R. */
#include "peq.h"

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
static void width_run(stereo_dsp *d, float *a, unsigned frames, int width) {
    if (width != d->width) {
        int percent = width ? width_percent(width - 1) : 100;
        d->width = width;
        d->to = (100 - percent) / (2.0f * (percent > 100 ? percent : 100));
        if (d->started) {
            d->ramp = d->feed.rate / 50;
            d->step = (d->to - d->mix) / d->ramp;
        } else {
            d->mix = d->to;
            d->ramp = 0;
        }
    }
    for (; frames && d->ramp; --frames, a += 2) {
        d->mix = --d->ramp ? d->mix + d->step : d->to;
        widen(a, d->mix);
    }
    if (!d->mix) return;
    float mix = d->mix;
    for (float *end = a + 2 * frames; a < end; a += 2) widen(a, mix);
}

void stereo_run(stereo_dsp *d, float *a, unsigned frames, int setting) {
    int width = setting >> WIDTH_SHIFT, level = setting & ((1 << WIDTH_SHIFT) - 1);
    if (width < 0 || width > WIDTH_STEPS || level > FEED_SURROUND) width = level = 0;
    if (width || d->width || d->ramp) width_run(d, a, frames, width);
    int room = level == FEED_SURROUND;
    if (!room) d->unavailable = 0;
    if (room && !d->room && !d->unavailable) {
        d->unavailable = d->feed.rate != 44100 && d->feed.rate != 48000;
#ifdef __mips__
        if (!d->unavailable) d->unavailable = !have_msa();
#endif
    }
    if (d->room || (room && !d->unavailable))
        surround_run(d, a, frames, level);
    else if ((!room && level) || d->feed.on)
        xfeed_run(&d->feed, a, frames, room ? 0 : level);
    d->started = 1;
}
