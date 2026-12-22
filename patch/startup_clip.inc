/* A startup clip's facts, read from an MP4's own boxes (startup_screen.c): nothing is decoded. The
 * includer sets CLIP_MS and CLIP_FPS, the limits. Its test is test/startup_clip.c. */
typedef struct {
    unsigned w, h, frames; /* the picture track's size and its samples */
    int h264, too_long, too_fast;
} mp4_clip_t;

static unsigned mp4_be32(const unsigned char *p) {
    return (unsigned)p[0] << 24 | (unsigned)p[1] << 16 | (unsigned)p[2] << 8 | p[3];
}
/* The box at `at`, within end: where its body starts and where the next box does; 0 when it
 * does not fit. */
static int mp4_box(const unsigned char *b, unsigned at, unsigned end, unsigned *body,
                   unsigned *next) {
    if (at > end || end - at < 8) return 0;
    unsigned size = mp4_be32(b + at), head = 8;
    if (size == 1) { /* a 64-bit size: only one that fits 32 bits */
        if (end - at < 16 || mp4_be32(b + at + 8)) return 0;
        size = mp4_be32(b + at + 12), head = 16;
    } else if (!size)
        size = end - at; /* to the end */
    if (size < head || size > end - at) return 0;
    *body = at + head, *next = at + size;
    return 1;
}
/* The first box of type from `at` to end: its body's start and length, 0 without one. */
static unsigned mp4_find(const unsigned char *b, unsigned at, unsigned end, const char *type,
                         unsigned *len) {
    for (unsigned body, next; mp4_box(b, at, end, &body, &next); at = next)
        if (!memcmp(b + at + 4, type, 4)) {
            *len = next - body;
            return body;
        }
    return 0;
}
/* mvhd's or mdhd's units a second and its length in them. */
static int mp4_time(const unsigned char *p, unsigned len, unsigned *scale, unsigned long long *dur) {
    if (len >= 32 && p[0] == 1) {
        *scale = mp4_be32(p + 20);
        *dur = (unsigned long long)mp4_be32(p + 24) << 32 | mp4_be32(p + 28);
    } else if (len >= 20 && p[0] == 0)
        *scale = mp4_be32(p + 12), *dur = mp4_be32(p + 16);
    else
        return 0;
    return *scale && *dur <= 0xffffffffu;
}
/* 1 with c filled when b's n bytes are an MP4 with a picture track this can read. The lengths are
 * compared by multiplying, never divided (no 64-bit division in the payload); a frame's grace on
 * the length and 2% on the rate, for an export's rounding. */
static int mp4_clip(const unsigned char *b, unsigned n, mp4_clip_t *c) {
    unsigned moov, end, len, scale, body, next, p;
    unsigned long long dur;
    memset(c, 0, sizeof *c);
    if (n < 16 || memcmp(b + 4, "ftyp", 4) || !(moov = mp4_find(b, 0, n, "moov", &len))) return 0;
    end = moov + len;
    /* the file's boxes end where the file does: one cut short (a copy that failed) is no clip */
    for (p = 0; mp4_box(b, p, n, &body, &next); p = next) {}
    if (p != n) return 0;
    if (!(p = mp4_find(b, moov, end, "mvhd", &len)) || !mp4_time(b + p, len, &scale, &dur))
        return 0;
    for (unsigned at = moov; mp4_box(b, at, end, &body, &next); at = next) {
        unsigned mdia, ml, minf, il, stbl, sl, tscale;
        unsigned long long tdur;
        if (memcmp(b + at + 4, "trak", 4) || !(mdia = mp4_find(b, body, next, "mdia", &ml)))
            continue;
        if (!(p = mp4_find(b, mdia, mdia + ml, "hdlr", &len)) || len < 12 ||
            memcmp(b + p + 8, "vide", 4))
            continue; /* the sound, or a text track */
        if (!(p = mp4_find(b, mdia, mdia + ml, "mdhd", &len)) ||
            !mp4_time(b + p, len, &tscale, &tdur))
            return 0;
        if (!(minf = mp4_find(b, mdia, mdia + ml, "minf", &il)) ||
            !(stbl = mp4_find(b, minf, minf + il, "stbl", &sl)))
            return 0;
        /* stsd: version and flags, the entry count, then the first entry: its size, its format,
         * 8 bytes, 16 more, the width and the height */
        if (!(p = mp4_find(b, stbl, stbl + sl, "stsd", &len)) || len < 44 || !mp4_be32(b + p + 4))
            return 0;
        c->h264 = !memcmp(b + p + 12, "avc1", 4) || !memcmp(b + p + 12, "avc3", 4);
        c->w = (unsigned)b[p + 40] << 8 | b[p + 41], c->h = (unsigned)b[p + 42] << 8 | b[p + 43];
        if (((p = mp4_find(b, stbl, stbl + sl, "stsz", &len)) ||
             (p = mp4_find(b, stbl, stbl + sl, "stz2", &len))) &&
            len >= 12)
            c->frames = mp4_be32(b + p + 8);
        c->too_long = dur * 1000 > (unsigned long long)(CLIP_MS + 1000 / CLIP_FPS) * scale;
        c->too_fast = c->frames > 4096 ||
                      (unsigned long long)c->frames * tscale * 100 > tdur * (CLIP_FPS * 100 + 50);
        return c->frames > 0;
    }
    return 0;
}
