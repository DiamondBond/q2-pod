/* Album backgrounds made once from a decoded cover. */
#include "navigation.h"
#include "theme.h"

/* A cover's colour as the ground behind white text, or a pale tint of it under Light Mode's ink.
 * ponytail: 3/8 and 1/4 of the cover are starting points; tune on the device. */
unsigned cover_tone(unsigned avg) {
    return ipod_paper() ? mix(avg, flat_page(), 3, 4) : mix(avg, 0, 5, 8);
}

/* Sample four points in each 8 px cell, smooth twice, then bilinearly expand.
 * Keep At a Glance at its original resolution. The softer backgrounds only need
 * a fifth-size bitmap. Cover Flow already has the pixels, in columns. */
int cover_blur(void **out, const unsigned char *data, const unsigned char *o, unsigned w,
               unsigned h, unsigned stride, int kind) {
    int lock = kind == BLUR_LOCK, shelf = kind == BLUR_SHELF;
    int width = lock ? 375 : BLUR_W, height = lock ? 320 : BLUR_H;
    int gw = (width + 7) / 8, gh = height / 8;
    typedef unsigned char cell[3];
    cell *cells = calloc(2u * (unsigned)(gw * gh), sizeof *cells);
    cell *grid = cells, *t = cells ? cells + gw * gh : 0;
    if (grid && !*out) *out = bitmap_create_ex(width, height, width * 4, shelf ? LCD_BGRA8888 : 1);
    unsigned *d = grid && *out ? (unsigned *)bitmap_lock_buffer_for_write(*out) : 0;
    if (!d) {
        free(cells);
        if (*out) bitmap_destroy(*out);
        *out = 0;
        return 0;
    }
    int px = lock ? 495 : 84; /* a square centred behind the screen */
    for (int j = 0; j < gh; ++j)
        for (int i = 0; i < gw; ++i) {
            unsigned sum[3] = { 0, 0, 0 };
            for (int k = 0; k < 4; ++k) { /* four points in the cell */
                int sx = i * 8 + 2 + (k & 1) * 4 + (px - width) / 2,
                    sy = j * 8 + 2 + (k >> 1) * 4 + (px - height) / 2;
                unsigned u = (unsigned)sx * w / (unsigned)px, v = (unsigned)sy * h / (unsigned)px;
                const unsigned char *p =
                    shelf ? data + u * stride + v * 4
                          : data + v * stride + u * 4; /* sx, sy < px: u < w, v < h */
                sum[0] += p[o[0]], sum[1] += p[o[1]], sum[2] += p[o[2]];
            }
            for (int c = 0; c < 3; ++c) grid[j * gw + i][c] = (unsigned char)(sum[c] / 4);
        }
    for (int pass = 0; pass < 2; ++pass) {
        for (int j = 0; j < gh; ++j)
            for (int i = 0; i < gw; ++i)
                for (int c = 0; c < 3; ++c) {
                    unsigned sum = 0, n = 0;
                    for (int y = j - 1; y <= j + 1; ++y)
                        for (int x = i - 1; x <= i + 1; ++x)
                            if (y >= 0 && y < gh && x >= 0 && x < gw)
                                sum += grid[y * gw + x][c], ++n;
                    t[j * gw + i][c] = (unsigned char)(sum / n);
                }
        cell *swap = grid;
        grid = t;
        t = swap;
    }
    unsigned line = bitmap_get_line_length(*out) / 4;
    int light = lock ? ipod_paper() : ipod_light();
    unsigned paper = light ? flat_page() : 0;
    unsigned page = flat_page();
    for (int y = 0; y < height; ++y) {
        int dim = (light ? 76 : 64) + y * 20 / height;
        int gy = y * 256 / 8 - 128, j = gy < 0 ? 0 : gy >> 8, fy = gy < 0 ? 0 : gy & 255;
        int j1 = j + 1 < gh ? j + 1 : gh - 1;
        for (int x = 0; x < width; ++x) {
            int gx = x * 256 / 8 - 128, i = gx < 0 ? 0 : gx >> 8, fx = gx < 0 ? 0 : gx & 255;
            int i1 = i + 1 < gw ? i + 1 : gw - 1;
            unsigned rgb = 0;
            for (int c = 0; c < 3; ++c) {
                int top = grid[j * gw + i][c] * (256 - fx) + grid[j * gw + i1][c] * fx,
                    bottom = grid[j1 * gw + i][c] * (256 - fx) + grid[j1 * gw + i1][c] * fx;
                unsigned v = (unsigned)(top * (256 - fy) + bottom * fy) >> 16;
                rgb |= v << (16 - 8 * c);
            }
            unsigned color = lock ? mix(rgb, paper, light ? 6 : 5, 8) : mix(rgb, paper, dim, 100);
            /* Meet the caption's plain paper before the reflection ends. */
            if (shelf && y > 16) color = mix(color, page, y < 40 ? y - 16 : 24, 24);
            d[(unsigned)y * line + (unsigned)x] = shelf ? 0xff000000u | color : RGBA(color);
        }
    }
    bitmap_unlock_buffer(*out);
    free(cells);
    *(unsigned short *)((char *)*out + 0xc) |= 1; /* BITMAP_FLAG_OPAQUE */
    return 1;
}

void blur_draw(canvas_t *canvas, void *image, int x, int y, int w, int h) {
    int src[4] = { 0, 0, BLUR_W, BLUR_H }, dst[4] = { x, y, w, h };
    canvas_draw_image(canvas, image, src, dst);
}
