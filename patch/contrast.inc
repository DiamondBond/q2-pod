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

/* Spectral Contrast. Both ears and both room sends get the same real gain.
 * Phase Cancellation sets the depth of a dip in the magnitude curve.
 * Build the two shapes on the loader thread. The points are extrema, so each
 * interval has zero slope at both ends in log frequency. */
static const struct {
    float hz, db;
} contour[] = { { 2500, 0 },
                { 2674.985f, -.207628f },
                { 3062.892f, .389002f },
                { 3547.329f, -.523423f },
                { 4004.223f, .403342f },
                { 4580.878f, -.751750f },
                { 5469.824f, .343f },
                { 6236.276f, -.806649f },
                { 6696.937f, .303810f },
                { 7075, 0 },
                { 8060, 0 },
                { 8466.968f, .106297f },
                { 9270.906f, -.149532f },
                { 10198.997f, .128603f },
                { 11916.422f, -.244928f },
                { 13028.251f, .297964f },
                { 14887.104f, -.251418f },
                { 15931.087f, .288258f },
                { 17398.621f, -.199682f },
                { 18172.672f, .013267f },
                { 20000, 0 } };

/* ln(a/b) = 2 atanh((a-b)/(a+b)). Only nearby frequencies are compared. */
static double log_ratio(double a, double b) {
    double v = (a - b) / (a + b), z = v * v;
    return 2 * v * (1 + z * (1. / 3 + z / 5));
}

static void contrast_prepare(spatial *x, unsigned rate) {
    for (unsigned k = 0; k < SHORT_BINS; ++k) {
        unsigned bin[] = { k, HOP + k, 2 * HOP - k, HOP - k };
        for (unsigned j = 0; j < 4; ++j) {
            double f = (double)(bin[j] * rate) / WINDOW;
            x->contour[k][j] = 1;
            if (f > contour[0].hz && f < contour[sizeof contour / sizeof *contour - 1].hz) {
                unsigned i = 1;
                while (f > contour[i].hz) ++i;
                double lo = contour[i - 1].hz, hi = contour[i].hz;
                double t = log_ratio(f, lo) / log_ratio(hi, lo);
                double db =
                    contour[i - 1].db + (contour[i].db - contour[i - 1].db) * t * t * (3 - 2 * t);
                x->contour[k][j] = pow(10, db * .05);
            }
            /* The upper contour starts at 8.06 kHz. The separate dip
             * remains available with either range. */
            x->presence[k][j] = f <= 7075 ? x->contour[k][j] : 1;
            /* Gaussian in octaves, 0.12667 octave wide at half depth. */
            if (f > 5500 && f < 11000) {
                double z = log_ratio(f, 7729.6) / (.126666666666667 * .6931471805599453);
                /* Below float gain resolution, drop the tail before its
                 * square can underflow at small slider settings. */
                double weight = pow(2, -4 * z * z);
                if (weight >= 1e-12) x->notch[k][j] = weight;
            }
        }
    }
}

/* Change depth without reloading the room or clearing its tail. The four
 * overlapping windows fade between settings. Only a control change needs
 * the Padé approximation of exp(-a), with 0 <= a <= 1.119. */
static void contrast_set(spatial *x, unsigned word) {
    if (x->contrast == word) return;
    x->contrast = word;
    if (!word) return;
    const four *curve = word & CONTRAST_PRESENCE ? x->presence : x->contour;
    float depth = ((word & ~CONTRAST_PRESENCE) - 1) * (.00005f * 2.302585093f);
    for (unsigned k = 0; k < SHORT_BINS; ++k) {
        four a = x->notch[k] * depth, square = a * a;
        four even = 120.f + 12.f * square, odd = a * (60.f + square);
        x->response[k] = curve[k] * ((even - odd) / (even + odd));
    }
}
