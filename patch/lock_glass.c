/* Slider: Glass, At a Glance's third slider (docs/internals.md#lock-screen): a pill of glass over
 * what is behind it, and over a picture a soft shade behind the clock as strong as the picture
 * needs. Both are worked out once for each ground and kept; every later paint copies. lock_glance.c
 * calls them, and draws the knob and the words. */
#include "navigation.h"

#define GLASS_SOFT 3   /* px each side of a softened pixel, twice over */
#define GLASS_WHITE 33 /* the white in the glass, of 255; its rim, brightest along the top */
#define GLASS_RIM 34
#define GLASS_RIM_TOP 74
#define PALE_WHITE 150 /* ... under Light Mode's dark ink */
#define PALE_RIM 40
#define WHITE_READS 118 /* the brightest grey white text reads on (4.5 to 1) */
#define DARK_READS 130  /* the darkest Light Mode's ink reads on */
#define SHADE_LEAST 100 /* the clock's shade at the top, of 255 */
#define SHADE_MOST 215

/* How much of pixel x, y a w x h pill covers, of 255. In half pixels: the edge a pixel wide runs
 * from squared radius (h - 1)^2 to (h + 1)^2, as blur_circle's. */
int pill_cover(int x, int y, int w, int h) {
    int px = 2 * x + 1, cx = px < h ? h : px > 2 * w - h ? 2 * w - h : px;
    int dx = px - cx, dy = 2 * y + 1 - h, out = dx * dx + dy * dy - (h - 1) * (h - 1);
    return out <= 0 ? 255 : out >= 4 * h ? 0 : 255 - 255 * out / (4 * h);
}

/* The canvas's w x h box on the screen's own pixels, when this paint draws all of it: 0 for a part
 * or a turned screen. */
static unsigned *screen_box(canvas_t *canvas, int w, int h) {
    void *lcd = P(canvas, CANVAS_LCD);
    int old[4], clip[4], x = I(canvas, CANVAS_X), y = I(canvas, CANVAS_Y);
    if (!lcd || I(lcd, LCD_W) != 375 || I(lcd, LCD_H) != 320 ||
        I(lcd, LCD_FORMAT) != LCD_BGRA8888 || I(lcd, LCD_LINE_LENGTH) != 375 * 4 || x < 0 ||
        y < 0 || x + w > 375 || y + h > 320)
        return 0;
    unsigned *fb = P(lcd, LCD_OFFLINE_FB);
    if (!fb || !clip_within(canvas, old, clip, x, y, w, h) || clip[2] != w || clip[3] != h)
        return 0;
    return fb + y * 375 + x;
}
static int luma(unsigned c) {
    return (int)((c >> 16 & 255) * 54 + (c >> 8 & 255) * 183 + (c & 255) * 19) >> 8;
}

/* One row or column of n pixels, step apart, each the mean of those GLASS_SOFT either side. */
static void soften(unsigned *p, int n, int step, unsigned *old) {
    int sum[3] = { 0, 0, 0 }, wide = 2 * GLASS_SOFT + 1;
    for (int i = 0; i < n; ++i) old[i] = p[i * step];
    for (int i = -GLASS_SOFT - 1; i < n + GLASS_SOFT; ++i) {
        int in = i < 0 ? 0 : i >= n ? n - 1 : i, at = i - GLASS_SOFT;
        int gone = at - GLASS_SOFT - 1 < 0 ? 0 : at - GLASS_SOFT - 1;
        for (int c = 0; c < 3; ++c) {
            sum[c] += (int)(old[in] >> 8 * c & 255);
            if (at >= 0) sum[c] -= (int)(old[gone] >> 8 * c & 255);
        }
        if (at >= 0)
            p[at * step] = 0xff000000u | (unsigned)(sum[2] / wide) << 16 |
                           (unsigned)(sum[1] / wide) << 8 | (unsigned)(sum[0] / wide);
    }
}

/* The glass at the canvas's 0, 0, w x h: *kept, made anew from what is on the screen when again.
 * Over a picture (soft) that is softened, and darkened until white words read on it. 1 when it is
 * up to date; 0 while no paint has drawn the whole slider, a plain see-through pill meanwhile. */
int lock_glass(void **kept, canvas_t *canvas, int w, int h, int again, int soft, int pale) {
    const unsigned *fb = again ? screen_box(canvas, w, h) : 0;
    unsigned *line = fb ? calloc((unsigned)w, sizeof *line) : 0; /* w > h */
    if (line && !*kept) *kept = opaque_frame(w, h, LCD_BGRA8888);
    unsigned *to = line && *kept ? (unsigned *)bitmap_lock_buffer_for_write(*kept) : 0;
    if (to) {
        int row = (int)bitmap_get_line_length(*kept) / 4, white = pale ? PALE_WHITE : GLASS_WHITE;
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < w; ++x) to[y * row + x] = fb[y * 375 + x];
        for (int pass = 0; soft && pass < 2; ++pass) {
            for (int y = 0; y < h; ++y) soften(to + y * row, w, 1, line);
            for (int x = 0; x < w; ++x) soften(to + x, h, row, line);
        }
        int most = 0, keep = 256; /* the brightest of a lattice, and how much of 256 stays */
        for (int y = 4; soft && y < h; y += 8)
            for (int x = 4; x < w; x += 8) {
                int l = luma(to[y * row + x]);
                if (l > most) most = l;
            }
        most = most * (255 - white) / 255;
        if (!pale && most > WHITE_READS - white) keep = (WHITE_READS - white) * 256 / most;
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < w; ++x) {
                int a = pill_cover(x, y, w, h);
                int in =
                    x && y && x < w - 1 && y < h - 1 ? pill_cover(x - 1, y - 1, w - 2, h - 2) : 0;
                unsigned c = mix(0, to[y * row + x], keep, 256), under = fb[y * 375 + x];
                int rim =
                    pale ? PALE_RIM : GLASS_RIM_TOP + (GLASS_RIM - GLASS_RIM_TOP) * y / (h - 1);
                c = mix(c, 0xffffff, white, 255);
                c = mix(c, pale ? 0x101820 : 0xffffff, rim * (255 - in) / 255, 255);
                to[y * row + x] = 0xff000000u | mix(under & 0xffffff, c & 0xffffff, a, 255);
            }
        bitmap_unlock_buffer(*kept);
        again = 0;
    } else if (fb) { /* no memory for it: the plain pill until the ground changes */
        if (*kept) bitmap_destroy(*kept);
        *kept = 0, again = 0;
    }
    free(line);
    rect_t r = { 0, 0, w, h };
    if (*kept && !again)
        canvas_draw_image(canvas, *kept, &r, &r);
    else
        fill_box(canvas, &r, (unsigned)(pale ? PALE_WHITE : GLASS_WHITE) << 24 | 0xffffffu,
                 (unsigned)h / 2);
    return !again;
}

/* How strong the clock's shade is at the top, of 255, for the picture now on the screen: what
 * brings the brightest tenth behind the clock (the darkest, pale) to where its ink reads. 0 while
 * no paint has drawn the whole picture. */
int lock_shade_need(canvas_t *canvas, int pale) {
    const unsigned *fb = screen_box(canvas, 375, 320);
    unsigned char count[256];
    int level = pale ? 0 : 255, left = 29, a;
    if (!fb) return 0;
    memset(count, 0, sizeof count);
    for (int y = 24; y < 84; y += 6)
        for (int x = 40; x < 330;
             x += 10) { /* 290 points, so a count of 255 at most is near enough */
            unsigned char *n = &count[luma(fb[y * 375 + x])];
            if (*n < 255) ++*n;
        }
    while (level != (pale ? 255 : 0) && (left -= count[level]) >= 0) level += pale ? 1 : -1;
    if (pale)
        a = level < DARK_READS ? (DARK_READS - level) * 255 / (245 - level) : 0;
    else
        a = level > WHITE_READS ? (level - WHITE_READS) * 255 / level : 0;
    a = a * 3 / 2; /* the shade has eased by the clock's last row */
    return a < SHADE_LEAST ? SHADE_LEAST : a > SHADE_MOST ? SHADE_MOST : a;
}
/* The shade: h rows of rgb from the top, a of 255 there and eased to none, no edge to be seen. */
void lock_shade(canvas_t *canvas, unsigned rgb, int a, int h) {
    int old[4], clip[4];
    if (!clip_within(canvas, old, clip, I(canvas, CANVAS_X), I(canvas, CANVAS_Y), 375, h)) return;
    for (int y = 0; y < h; ++y) {
        int v = a - a * (y * y / 4) * (3 * h - 2 * y) / (h * h / 4 * h);
        if (v > 0) bar_rect(canvas, (RGBA(rgb) & 0xffffffu) | (unsigned)v << 24, 0, y, 375, 1);
    }
}