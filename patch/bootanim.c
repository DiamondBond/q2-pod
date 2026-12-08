/* Startup GIF picker. Store a screen-oriented GIF in internal flash; the card
 * is not needed at boot. The existing boot-logo JPEG remains the fallback. */
#include "navigation.h"
#define DST "/mnt/data/startup.gif"
#define DIR "/mnt/mmc/.q2/bootanimations"
#define SRC "/mnt/data/startup-input.gif"
#define PAL "/mnt/data/startup-pal.png"
#define MAX (512 * 1024)
#define FILES 128
#ifdef PEQ_HOST
#define su_nice(n) ((void)(n))
#else
/* demo has no nice import; Linux o32's, as chapters.c's calls */
int su_nice(int n);
__asm__(".set push\n.set noreorder\n"
        ".globl su_nice\nsu_nice:\nli $v0,4034\nsyscall\njr $ra\nnop\n"
        ".set pop\n");
#endif

static struct {
    void *page, *row;
    char **files, src[600];
    int n, want;
    unsigned timer;
    unsigned long thread;
    volatile int busy, ok;
} su __attribute__((section(".scratch")));

/* Bound frame rectangles, count and duration before handing data to ffmpeg. */
static int valid_gif(const unsigned char *b, unsigned n, unsigned w, unsigned h) {
    if (!b || n < 14 || (memcmp(b, "GIF87a", 6) && memcmp(b, "GIF89a", 6)) ||
        (unsigned)(b[6] | b[7] << 8) != w || (unsigned)(b[8] | b[9] << 8) != h)
        return 0;
    unsigned i = 13, frames = 0, total = 0, delay = 10;
    if (b[10] & 128) i += 3u << ((b[10] & 7) + 1);
    while (i < n) {
        if (b[i] == 0x3b) return frames && i == n - 1 && frames * 100 <= total * 15 + 10;
        if (b[i] == 0x21 && n - i >= 3) {
            if (b[i + 1] == 0xf9) {
                if (n - i < 8 || b[i + 2] != 4 || b[i + 7]) return 0;
                delay = b[i + 4] | b[i + 5] << 8;
                if (delay < 2) delay = 10;
            }
            i += 2;
        } else if (b[i] == 0x2c && n - i >= 11) {
            unsigned x = b[i + 1] | b[i + 2] << 8, y = b[i + 3] | b[i + 4] << 8;
            unsigned fw = b[i + 5] | b[i + 6] << 8, fh = b[i + 7] | b[i + 8] << 8;
            if (!fw || !fh || x + fw > w || y + fh > h || delay < 6 || ++frames > 45 ||
                (total += delay) > 300)
                return 0;
            delay = 10;
            unsigned flags = b[i + 9];
            i += 11;
            if (flags & 128) i += 3u << ((flags & 7) + 1);
        } else
            return 0;
        while (i < n && b[i]) i += 1 + b[i];
        if (i >= n) return 0;
        ++i;
    }
    return 0;
}
static int checked(const char *path, unsigned w, unsigned h) {
    unsigned n = 0;
    unsigned char *b = read_all(path, MAX, &n);
    int ok = valid_gif(b, n, w, h);
    free(b);
    return ok;
}
static int convert(int pass, unsigned *left) {
    int pid = fork();
    if (!pid) {
        child_oom_first();
        su_nice(19);
        if (!pass)
            execl("/usr/bin/ffmpeg", "/usr/bin/ffmpeg", "-nostdin", "-v", "quiet", "-y", "-i",
                  SRC, "-t", "3", "-vf", "transpose=clock,palettegen", PAL, (char *)0);
        else
            execl("/usr/bin/ffmpeg", "/usr/bin/ffmpeg", "-nostdin", "-v", "quiet", "-y", "-i",
                  SRC, "-i", PAL, "-t", "3", "-lavfi", "transpose=clock[a];[a][1:v]paletteuse",
                  "-f", "gif", DST ".tmp", (char *)0);
        child_exit(127);
    }
    return pid > 0 && !ff_reap(pid, left);
}
/* Decode only the exact bytes validated, never reopen the card path in ffmpeg. */
static int stage(void) {
    unsigned n = 0;
    unsigned char *b = read_all(su.src, MAX, &n);
    int ok = valid_gif(b, n, 375, 320);
    if (ok) {
        void *f = fopen(SRC, "wb");
        ok = 0;
        if (f) {
            int written = fwrite(b, 1, n, f) == n;
            ok = !fclose(f) && written;
        }
    }
    free(b);
    return ok;
}
static void *job(void *unused) {
    unsigned left = FF_WAIT_MS;
    su.ok = card_room("/mnt/data", 5, 0) && stage() && convert(0, &left) && convert(1, &left) &&
            checked(DST ".tmp", 320, 375) && !rename(DST ".tmp", DST);
    unlink(SRC), unlink(PAL), unlink(DST ".tmp");
    su.busy = 0;
    return 0;
}
static void su_text(void) {
    if (su.row)
        row_label(su.row, access(DST, 0) ? "Startup Screen: Default" : "Startup Screen: Animation");
}
static void drop(void) {
    for (int i = 0; i < su.n; ++i) free(su.files[i]);
    free(su.files);
    su.files = 0;
    su.n = 0;
}
static int by_path(const void *a, const void *b) {
    return strcmp(*(char *const *)a, *(char *const *)b);
}
static int pick(void *ctx, event_t *event);
static int preparing(void *ctx, event_t *event) { return 0; }
static void show(void) {
    drop();
    su.files = calloc(FILES, sizeof *su.files);
    void *d = su.files && card_mounted() ? opendir(DIR) : 0;
    for (struct dirent *e; d && su.n < FILES && (e = readdir(d));) {
        const char *ext = strrchr(e->d_name, '.');
        if (e->d_name[0] == '.' || !ext || strcasecmp(ext, ".gif")) continue;
        char path[600];
        tk_snprintf(path, sizeof path, DIR "/%s", e->d_name);
        if ((su.files[su.n] = strdup(path))) ++su.n;
    }
    if (d) closedir(d);
    if (su.n) qsort(su.files, su.n, sizeof *su.files, by_path);
    widget_destroy_children(su.page);
    widget_t *title = page_title(su.page, "Startup Screen", su.n);
    int top = I(title, W_H);
    widget_t *view = scroll_view_create(su.page, 0, top, 375, client_h() - top);
    widget_set_prop_int(view, "yslidable", 1);
    widget_set_prop_int(view, "xslidable", 0);
    widget_set_prop_int(view, "virtual_h", ((su.n + 3) / 3) * 104);
    for (int i = 0; i <= su.n; ++i) {
        widget_t *tile = list_item_create(view, 7 + i % 3 * 120, i / 3 * 104, 120, 104);
        widget_use_style(tile, "s_listitem_black");
        widget_on(tile, EVT_CLICK, pick, (void *)(long)i);
        if (!i) {
            widget_t *label = label_create(tile, 0, 0, 120, 104);
            widget_set_text_utf8(label, "Default");
        } else {
            char url[640];
            tk_snprintf(url, sizeof url, "file://%s", su.files[i - 1]);
            char *ext = strrchr(url, '.');
            if (ext) memcpy(ext, ".jpg", sizeof ".jpg");
            widget_t *image = image_create(tile, 10, 9, 100, 86);
            image_base_set_image(image, url);
            image_set_draw_type(image, IMAGE_DRAW_CENTER);
        }
    }
    page_push(view, 1);
    su_text();
}
static int poll(const void *unused) {
    if (su.busy) return 8;
    su.timer = 0;
    if (su.page) {
        show();
        toast(su.ok ? "Startup screen saved. Restart to view."
                    : "GIF: 375x320, 512 KB, 3 s, 15 fps max; or save failed");
    }
    su_text();
    return 0;
}
static int apply(const void *unused) {
    su.timer = 0;
    if (!su.page) return 0;
    if (!su.want) {
        if (!access(DST, 0) && unlink(DST)) toast("Could not restore default");
        show();
        return 0;
    }
    if (su.want > su.n) return 0;
    const char *path = su.files[su.want - 1];
    tk_snprintf(su.src, sizeof su.src, "%s", path);
    su.busy = 1;
    if (pthread_create(&su.thread, 0, job, 0)) {
        su.busy = 0;
        toast("Could not save startup GIF");
        return 0;
    }
    pthread_detach(su.thread);
    void *view = page_list(su.page, su.page, 0, "Startup Screen", 1, 48);
    page_row_detail(view, 0, "Preparing animation", 0, preparing);
    rearm(&su.timer, poll, 300);
    return 0;
}
static int pick(void *ctx, event_t *event) {
    if (!su.busy) {
        su.want = (int)(long)ctx;
        rearm(&su.timer, apply, 1);
    }
    return 0;
}
static int su_closed(void *ctx, event_t *event) {
    stop_timer(&su.timer);
    su.page = 0;
    drop();
    su_text();
    return 0;
}
static int su_keyup(void *ctx, event_t *event) {
    if (I(event, EVENT_KEY) != KEY_RETURN) return 0;
    if (!su.busy) navigator_back();
    return STOP;
}
static int su_open(void *ctx, event_t *event) {
    if (!su.page && !su.busy && (su.page = page_open("startup_page", su_closed, su_keyup))) show();
    return 0;
}
static int su_shown(void *ctx, event_t *event) {
    su_text();
    return 0;
}
static int su_row_gone(void *ctx, event_t *event) {
    if (ctx == su.row) su.row = 0;
    return 0;
}
/* Display > Appearance's Startup Screen row. */
void startup_row(void *win, void *view) {
    if (!view) return;
    su.row = list_row(view, "system_display", su_open, 0);
    widget_on(su.row, EVT_DESTROY, su_row_gone, su.row);
    su_text();
    widget_on(win, EVT_WINDOW_FOREGROUND, su_shown, 0);
}
