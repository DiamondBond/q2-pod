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

/* DSE Field. Modified to keep the centre send fixed as the backing changes.
 * Measure the recording before either response, using the same 1024-frame
 * analysis and 256-frame hop as DSE X. */
static void field_split(spatial *x, pair *front, pair *room, const float *in) {
    spatial_stream *v = &x->stream;
    scene_state *s = &v->scene;
    if (x->width && !(s->tick++ % 4)) s->lag = delayed_copy(x, in);
    float sum = 0, roots = 0, difference = 0, balance = 0, steady = 0;
    four prev = { 0 };
    unsigned at = 0;
    /* Twelve half-octaves and the two outside bands. Interpolate between
     * centres so a note moving across a boundary has no abrupt change. */
    for (unsigned j = 0; j <= BANDS + 1; ++j) {
        unsigned lo = j ? x->edges[j - 1] : 0;
        unsigned hi = j <= BANDS ? x->edges[j] : FREQ;
        const double *a = x->power[lo], *z = x->power[hi];
        covariance band = { z[0] - a[0], z[1] - a[1], z[2] - a[2], z[3] - a[3] };
        spatial_bin *b = v->bin + j;
        follow_power(&b->band, band);
        float power = band.l + band.r;
        float level = b->band.l + b->band.r;
        float common = 2 * b->band.re / (level + 1e-15f);
        if (j && j <= BANDS) {
            sum += level;
            roots += __builtin_sqrtf(level);
            difference += level - 2 * b->band.re;
            balance += b->band.l - b->band.r;
            /* A sustained chord can have a low crest. Require spectral
             * occupancy as well as persistence to call a passage dense. */
            float rate = s->frames ? .045f : 1;
            b->mid = track_power(b->mid, power, rate);
            b->side = track_power(b->side, __builtin_sqrtf(power), rate);
            steady += unit(b->side * b->side / (b->mid + 1e-15f));
        }
        float rise = unit((power - 1.8f * b->energy) / (power + 1e-15f));
        b->energy = track_power(b->energy, power, .29f);
        b->rise = track_power(b->rise, rise, rise > b->rise ? 1 : .32f);
        /* A kick over a held voice should lift only the rising bands.
         * Both ears share the same gain. Never send that lift to the room. */
        float hit = b->rise < v->impact ? b->rise : v->impact;
        float lift = 1 + x->dynamics * hit * (j < 10 ? .84f : .48f);
        /* A single pan has rank one even off centre. Extra width requires
         * independent detail and room to widen it. Leave phase effects alone. */
        float diffuse = smooth_level((spread(&b->band) - .035f) / .55f);
        float open = diffuse * smooth_level((common - .04f) / .44f);
        float width = x->width * (1 - s->lag) * open * (1 - b->rise);
        b->width = track_power(b->width, width, width > b->width ? .17f : .43f);
        /* The front and its reflections can nearly cancel at one ear.
         * Keep the common signal at the gain used by field.py. Smooth
         * changes to the difference signal before it enters the room. */
        float send = (.96f - .28f * diffuse - .06f * b->rise) * (1 - .4f * unit(-common));
        b->send_side = track_power(b->send_side, send, s->frames ? .08f : 1);
        four next = { .9f, b->send_side, b->width, lift };
        if (!j) prev = next;
        unsigned end = j <= BANDS ? (lo + hi) / 2 : FREQ;
        four step = (next - prev) * (1.f / (end - at));
        for (unsigned k = at; k < end; ++k) {
            four g = prev + step * (float)(k - at);
            g[2] *= x->taper[k];
            x->gain[k] = g;
        }
        at = end;
        prev = next;
    }

    /* A wide or dense mix needs fewer new reflections from the sides.
     * Let both channels' existing reflections decay at their own rate. */
    if (!s->frames) s->room = 1;
    if (sum > 1e-12f) {
        float occupied = smooth_level((roots * roots / (BANDS * sum) - .48f) / .34f);
        float dense = occupied * smooth_level((steady / BANDS - .66f) / .25f);
        /* Subtract the left/right imbalance before treating side energy
         * as existing space. A single instrument panned hard left or
         * right has equal mid and side power, but only one image. */
        float stereo = (difference - __builtin_fabsf(balance)) / (2 * sum);
        float wide = smooth_level((stereo - .16f) / .29f);
        float space = 1 - .43f * (dense > wide ? dense : wide);
        float target = space - .08f * v->impact;
        s->room += (target < s->room ? .08f : .04f) * (target - s->room);
    }
    s->frames = 1;

    for (unsigned k = 0; k < SHORT_BINS; ++k) {
        four m = x->gain[k], d = x->gain[HOP + k], width = x->gain[2 * HOP - k],
             lift = x->gain[HOP - k];
        transpose(&m, &d, &width, &lift);
        vector l = unpack(&front[k].l), r = unpack(&front[k].r);
        vector mid = spatial_scale(add(l, r), (four){ .5f, .5f, .5f, .5f });
        vector side = spatial_scale(sub(l, r), (four){ .5f, .5f, .5f, .5f });
        vector wet_m = spatial_scale(mid, m), wet_s = spatial_scale(side, d * s->room);
        pack(&room[k].l, add(wet_m, wet_s));
        pack(&room[k].r, sub(wet_m, wet_s));
        mid = spatial_scale(mid, lift);
        side = spatial_scale(side, lift * (1.f + width));
        pack(&front[k].l, add(mid, side));
        pack(&front[k].r, sub(mid, side));
    }
}
