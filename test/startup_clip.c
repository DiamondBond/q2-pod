/* Host test of patch/startup_clip.inc (cc -I patch test/startup_clip.c): clip FILE... prints what
 * the Startup Screen would say of each. With -fuzz FILE it also feeds cut and damaged copies
 * through the reader (run under ASan). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CLIP_MS 5000
#define CLIP_FPS 25
#include "startup_clip.inc"

static const char *say(const unsigned char *b, unsigned n) {
    mp4_clip_t c;
    static char out[160];
    if (!mp4_clip(b, n, &c)) return "Pick an MP4 Video";
    snprintf(out, sizeof out, "%s%ux%u %u frames%s%s", c.h264 ? "h264 " : "NOT-H264 ", c.w, c.h,
             c.frames, c.too_long ? " TOO-LONG" : "", c.too_fast ? " TOO-FAST" : "");
    return out;
}
int main(int argc, char **argv) {
    int fuzz = argc > 1 && !strcmp(argv[1], "-fuzz");
    for (int i = 1 + fuzz; i < argc; ++i) {
        FILE *f = fopen(argv[i], "rb");
        if (!f) return 1;
        fseek(f, 0, 2);
        long n = ftell(f);
        fseek(f, 0, 0);
        unsigned char *b = malloc(n);
        if (fread(b, 1, n, f) != (size_t)n) return 1;
        fclose(f);
        printf("%-34s %7ld  %s\n", strrchr(argv[i], '/') ? strrchr(argv[i], '/') + 1 : argv[i], n,
               say(b, n));
        if (fuzz) {
            unsigned long runs = 0;
            mp4_clip_t c;
            for (long cut = 0; cut < n;
                 cut +=
                 cut < 4096
                     ? 1
                     : 997) { /* every short length: an exact-size copy, so ASan sees an overread */
                unsigned char *t = malloc(cut ? cut : 1);
                memcpy(t, b, cut);
                mp4_clip(t, cut, &c), ++runs;
                free(t);
            }
            srand(1);
            unsigned char *t = malloc(n);
            for (int k = 0; k < 200000; ++k) { /* a few bytes changed, mostly in the boxes' heads */
                memcpy(t, b, n);
                for (int j = 0; j < 1 + rand() % 4; ++j) t[rand() % (n < 4096 ? n : 4096)] = rand();
                mp4_clip(t, n, &c), ++runs;
            }
            for (int k = 0; k < 20000; ++k) {
                memcpy(t, b, n);
                for (int j = 0; j < 1 + rand() % 4; ++j) t[rand() % n] = rand() % 3 ? 0xff : 0;
                mp4_clip(t, n, &c), ++runs;
            }
            free(t);
            printf("  fuzz: %lu runs, no fault\n", runs);
        }
        free(b);
    }
    return 0;
}
