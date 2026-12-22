/* Startup Screen (docs/boot.md#startup-animation): Appearance's row opens a page of three choices.
 * Default is the firmware's own splash (or the card's boot logo). Image and Animation list the
 * card's pictures or small videos; the one picked is checked from its own header first.
 * An animation is a clip made for the screen on a computer (ANIM_W x ANIM_H, H.264, at most
 * CLIP_MS, CLIP_FPS and ANIM_MAX): it is copied to ANIM_DST as it is. Nothing is converted on the
 * Q2, and at power-on nothing is scaled (startup_play.c only turns it). An image, once the user
 * agrees (playback pauses), is made once by ffmpeg at the lowest priority into IMAGE_DST: filling
 * the screen, cut to it, turned as the framebuffer is (tools/build.py LOGO_HOOK). Only one of the
 * two is ever kept: a new one removes the other, and Default removes both. Then the page offers a
 * restart. A GIF or JPEG frames saved by an earlier version (/mnt/data/boot-gif*) are neither
 * played nor removed here. */
#include "navigation.h"

#define ANIM_DST "/mnt/data/startup.mp4"  /* tools/build.py ANIM */
#define IMAGE_DST "/mnt/data/startup.jpg" /* tools/build.py STARTUP_IMAGE */
/* the animation's first frame, which the splash makes once and shows before it plays (ANIM_FIRST):
 * it goes whenever the animation changes, so the next power-on makes it again */
#define FIRST_DST "/mnt/data/startup-first.jpg"
#define SU_MAX (5 * 1024 * 1024 / 2)  /* 2.5 MB, the picked image */
#define SU_MADE_MAX (2 * 1024 * 1024) /* the made image, read back to be checked */
/* The clip, and so its copy: /mnt/data is 17.7 MB (docs/hardware.md) and holds the library's
 * database, the playlists, the settings and the EQ presets too. */
#define ANIM_MAX (1024 * 1024)
/* The screen's size. H.264 takes no odd width, so a clip is 376 across and the splash leaves its
 * last column off (startup_play.c); one of 375, from a codec setting that allows it, plays the
 * same. */
#define ANIM_W 376
#define ANIM_H 320
#define CLIP_MS 5000 /* tools/build.py ANIM_MAX_S, startup_play.c BOOT_SECS */
#define CLIP_FPS 25  /* startup_play.c FPS: the most the splash shows */
#define IMAGE_W 720
#define IMAGE_H 540
/* an image fills the 375 x 320 screen, the middle kept, then is turned as the framebuffer is */
#define SU_FILL "scale=375:320:force_original_aspect_ratio=increase,crop=375:320,transpose=clock"
/* left free on /mnt/data once it is saved: settings and the library */
#define SU_SPARE_MB 4
#define SU_FILES 256 /* the most the list shows */
#define SU_DEPTH 2   /* the card's root and two levels of folders under it */

#ifdef PEQ_HOST
#define su_nice(n) ((void)(n))
#else
/* demo has no nice import; Linux o32's, as chapters.c's calls */
int su_nice(int n);
__asm__(".set push\n.set noreorder\n"
        ".globl su_nice\nsu_nice:\nli $v0,4034\nsyscall\njr $ra\nnop\n"
        ".set pop\n");
#endif

enum { SU_DEFAULT, SU_IMAGE, SU_ANIM };
extern int ringnav_reboot(void); /* playback.c: the queue saved, then stock's reboot */

static struct {
    widget_t *page, *row, *status;
    char **files, src[600]; /* src: the job's own copy of the picked path */
    int n, kind, want;
    unsigned timer;
    unsigned long thread;
    volatile int busy, pid; /* pid: the image's ffmpeg, while it runs */
    const char *volatile err;
} su __attribute__((section(".scratch")));

#include "startup_clip.inc" /* mp4_clip: the clip's size, length and rate from its own boxes */

/* What is wrong with the clip in b's n bytes, or 0. */
static const char *su_clip(const unsigned char *b, unsigned n) {
    mp4_clip_t c;
    if (!mp4_clip(b, n, &c)) return N_("Pick an MP4 video");
    if (!c.h264) return N_("This video is not H.264");
    if ((c.w != ANIM_W && c.w != ANIM_W - 1) || c.h != ANIM_H)
        return N_("This video is not 376x320");
    if (c.too_long) return N_("This video is over 5 seconds");
    if (c.too_fast) return N_("This video is over 25 frames a second");
    return 0;
}

/* What is wrong with path for kind, or 0. */
static const char *su_check(const char *path, int kind) {
    int w = 0, h = 0;
    long size = file_size(path);
    if (size < 0) return N_("Could not read this file");
    if (kind == SU_IMAGE) {
        if (size > SU_MAX) return N_("This file is over 2.5 MB");
        if (!picture_size(path, &w, &h)) return N_("Pick a JPEG or PNG");
        return w > IMAGE_W || h > IMAGE_H ? N_("This picture is over 720x540") : 0;
    }
    if (size > ANIM_MAX) return N_("This video is over 1 MB");
    unsigned n = 0;
    unsigned char *b = read_all(path, ANIM_MAX, &n);
    const char *err = b ? su_clip(b, n) : N_("Could not read this file");
    free(b);
    return err;
}

/* Stock ffmpeg on the picked image at the lowest priority, waited for, killed first if memory runs
 * out; 1 when it succeeded. */
static int su_ffmpeg(const char *src) {
    int status, pid = fork();
    if (!pid) {
        child_oom_first();
        su_nice(19); /* the player always first */
        execl("/usr/bin/ffmpeg", "/usr/bin/ffmpeg", "-nostdin", "-v", "quiet", "-y", "-i", src,
              "-vf", SU_FILL, "-frames:v", "1", "-pix_fmt", "yuvj444p", "-q:v", "2", "-f", "mjpeg",
              IMAGE_DST ".tmp", (char *)0);
        child_exit(127);
    }
    su.pid = pid;
    int ok = pid > 0 && waitpid(pid, &status, 0) == pid && !status;
    su.pid = 0;
    return ok;
}

/* The made image (IMAGE_DST's .tmp) read back: the JPEG stock display_logo draws. */
static int su_made_ok(void) {
    unsigned n = 0;
    unsigned char *b = read_all(IMAGE_DST ".tmp", SU_MADE_MAX, &n);
    int ok = b && jpeg_size(b, n) == (320u << 16 | 375);
    free(b); /* (/mnt/data is mounted sync: ffmpeg's file is on flash when it ends) */
    return ok;
}

/* The thread: the picked file into its kind's file; the other kind's goes once it is there. A clip
 * is read whole (ANIM_MAX at most), checked again as read and written beside the old one, which
 * stays until the new one is on flash: the two are 2 MB together at most, for a moment. */
static void *su_job(void *unused) {
    const char *src = su.src, *err = 0;
    int kind = su.kind, ok;
    if (!card_room("/mnt/data", ((kind == SU_ANIM ? ANIM_MAX : SU_MADE_MAX) >> 20) + SU_SPARE_MB,
                   0))
        err = N_("Not enough room for the startup screen");
    else {
        if (kind == SU_ANIM) {
            unsigned n = 0;
            unsigned char *b = read_all(src, ANIM_MAX, &n);
            ok = b && !su_clip(b, n) && blob_io(ANIM_DST, ANIM_DST ".tmp", b, n, 1);
            free(b);
        } else
            ok = su_ffmpeg(src) && su_made_ok() && !rename(IMAGE_DST ".tmp", IMAGE_DST);
        if (ok)
            unlink(kind == SU_ANIM ? IMAGE_DST : ANIM_DST),
                unlink(FIRST_DST); /* only one is kept */
        else
            err = kind == SU_ANIM ? N_("Could not save the startup screen")
                                  : N_("Could not make the startup screen");
    }
    unlink(ANIM_DST ".tmp"), unlink(IMAGE_DST ".tmp");
    su.err = err;
    su.busy = 0;
    return 0;
}

/* USB mode (navigation.c ringnav_usbmode, where the card's other jobs end): the image's ffmpeg is
 * killed, a clip's read is a megabyte at most, and either is waited for, 2 s at most. */
void startup_card_away(void) {
    if (su.pid > 0) chapter_kill(su.pid, 9);
    for (int i = 0; su.busy && i < 100; ++i) sleep_ms(20);
}

static int su_current(void) {
    return !access(ANIM_DST, 0) ? SU_ANIM : !access(IMAGE_DST, 0) ? SU_IMAGE : SU_DEFAULT;
}
static const char *const su_names[] = { N_("Default"), N_("Image"), N_("Animation") };

static void su_text(void) {
    const char *value = tr(su_names[su_current()]);
    char text[96];
    if (!su.row) return;
    if (theme()->set_text) {
        list_value(su.row, tr("Startup Screen"), value);
        return;
    }
    tk_snprintf(text, sizeof text, "%s: %s", tr("Startup Screen"), value);
    row_label(su.row, text);
}

static void su_drop_files(void) {
    for (int i = 0; i < su.n; ++i) free(su.files[i]);
    free(su.files);
    su.files = 0;
    su.n = 0;
}

static int su_by_path(const void *a, const void *b) {
    return strcmp(*(char *const *)a, *(char *const *)b);
}

/* A .mp4 (kind SU_ANIM) or a .jpg, .jpeg or .png that is not hidden. */
static int su_file(const char *name, int kind) {
    const char *dot = strrchr(name, '.');
    if (name[0] == '.' || !dot++) return 0;
    if (kind == SU_ANIM) return !strcasecmp(dot, "mp4");
    return !strcasecmp(dot, "jpg") || !strcasecmp(dot, "jpeg") || !strcasecmp(dot, "png");
}
/* dir's files of kind, and its folders' to depth more levels, into su.files. Of the videos, only
 * those small enough to be a clip: the card's films stay out of the list. */
static void su_scan(const char *dir, int depth) {
    void *d = opendir(dir);
    char path[600];
    for (struct dirent *e; d && su.n < SU_FILES && (e = readdir(d));) {
        if (e->d_name[0] == '.') continue;
        tk_snprintf(path, sizeof path, "%s/%s", dir, e->d_name);
        if ((e->d_type == 8 || !e->d_type) && su_file(e->d_name, su.kind) &&
            (su.kind != SU_ANIM || file_size(path) <= ANIM_MAX)) {
            if ((su.files[su.n] = strdup(path))) ++su.n;
        } else if ((e->d_type == 4 || !e->d_type) && depth)
            su_scan(path, depth - 1);
    }
    if (d) closedir(d);
}

static int su_choice(void *ctx, event_t *event);
static int su_pick(void *ctx, event_t *event);
static int su_poll(const void *unused);

/* The three choices, the one in use saying so in its second line. */
static void su_main(void) {
    static const char *const details[] = { N_("The built-in screen"),
                                           N_("A JPEG or PNG from the card"),
                                           N_("A video from the card, up to 5 s") };
    int now = su_current();
    su_drop_files();
    su.status = 0;
    widget_t *view = page_list(su.page, su.page, 0, tr("Startup Screen"), 3, 64);
    for (int i = 0; i < 3; ++i) {
        char detail[96];
        if (i == now)
            tk_snprintf(detail, sizeof detail, "%s: %s", tr("In use"), tr(details[i]));
        else
            tk_snprintf(detail, sizeof detail, "%s", tr(details[i]));
        page_row_detail(view, i, tr(su_names[i]), detail, su_choice);
    }
    ringnav_select(view, now, 3);
    su_text();
}

/* The card's files of su.kind, by path, each its name over its folder. */
static void su_list(void) {
    su_drop_files();
    su.files = calloc(SU_FILES, sizeof *su.files);
    if (su.files && card_mounted()) su_scan("/mnt/mmc", SU_DEPTH);
    qsort(su.files, (unsigned)su.n, sizeof *su.files, su_by_path);
    widget_t *view = page_list_or(
        su.page, su.page, su.kind == SU_ANIM ? tr("Choose an Animation") : tr("Choose an Image"),
        su.kind == SU_ANIM ? tr("No videos under 1 MB on the card") : tr("No pictures on the card"),
        su.n, 64);
    for (int i = 0; i < su.n; ++i) {
        const char *path = su.files[i] + sizeof "/mnt/mmc" - 1, *slash = strrchr(path, '/');
        char folder[300];
        tk_snprintf(folder, sizeof folder, "%.*s", slash > path ? (int)(slash - path) : 1, path);
        page_row_detail(view, i, slash + 1, folder, su_pick);
    }
    if (su.n) ringnav_select(view, 0, su.n);
}

/* Clicks only schedule (a click never destroys its own row); these run from the timer. */
static int su_choose(const void *unused) {
    su.timer = 0;
    if (su.want == SU_DEFAULT) {
        unlink(ANIM_DST), unlink(IMAGE_DST), unlink(FIRST_DST);
        toast(tr("Startup screen set to Default"));
        su_main();
    } else {
        su.kind = su.want;
        su_list();
    }
    return 0;
}
static int su_choice(void *ctx, event_t *event) {
    su.want = (int)(long)ctx;
    rearm(&su.timer, su_choose, 1);
    return 0;
}

static int su_start(const void *unused) {
    struct {
        int kind, ms;
        char text[0x400];
    } prompt = { 1, 0, { 0 } };
    tk_snprintf(prompt.text, sizeof prompt.text, "%s", tr("Music pauses while it's made."));
    su.timer = 0;
    const char *err = su_check(su.files[su.want], su.kind);
    if (err) {
        toast(tr(err));
        return 0;
    }
    if (su.kind != SU_ANIM) { /* a clip is only copied: nothing to agree to or to pause for */
        if (navigator_to_with_context("dialog/confirminfo_dialog", &prompt) != 10 || !su.page)
            return 0;
        media_set_playing(0);
    }
    tk_snprintf(su.src, sizeof su.src, "%s", su.files[su.want]);
    su.busy = 1, su.err = 0;
    if (pthread_create(&su.thread, 0, su_job, 0)) {
        su.busy = 0;
        toast(tr("Could not make the startup screen"));
        return 0;
    }
    pthread_detach(su.thread);
    widget_t *view = page_list(su.page, su.page, 0, tr("Startup Screen"), 1, 48);
    su.status = page_row_detail(
        view, 0, su.kind == SU_ANIM ? tr("Copying the video") : tr("Making the image"), 0, su_pick);
    rearm(&su.timer, su_poll, 300);
    return 0;
}
static int su_pick(void *ctx, event_t *event) {
    if (su.busy || !su.files) return 0;
    su.want = (int)(long)ctx;
    rearm(&su.timer, su_start, 1);
    return 0;
}

/* The job watched while it runs, then the restart offer. */
static int su_poll(const void *unused) {
    if (su.busy) return 8; /* RET_REPEAT */
    su.timer = 0;
    if (!su.page) return 0;
    if (su.err) {
        toast(tr(su.err));
        su_main();
        return 0;
    }
    su_main();
    struct {
        int kind, ms;
        char text[0x400];
    } prompt = { 1, 0, { 0 } };
    tk_snprintf(prompt.text, sizeof prompt.text, "%s", tr("Startup screen ready. Restart now?"));
    if (navigator_to_with_context("dialog/confirminfo_dialog", &prompt) == 10) ringnav_reboot();
    return 0;
}

static int su_closed(void *ctx, event_t *event) {
    stop_timer(&su.timer); /* a running job finishes on its own; su_main reads the result */
    su.page = su.status = 0;
    su_drop_files();
    su_text();
    return 0;
}
/* Return goes back from a file list to the choices, else closes; not while the job runs. */
static int su_keyup(void *ctx, event_t *event) {
    if (I(event, EVENT_KEY) != KEY_RETURN) return 0;
    if (!su.busy && su.files)
        su_main();
    else if (!su.busy)
        navigator_back();
    return STOP;
}

static int su_open(void *ctx, event_t *event) {
    if (su.page || su.busy || !(su.page = page_open("startup_page", su_closed, su_keyup))) return 0;
    su_main();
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
/* Appearance's Startup Screen row. */
void startup_row(widget_t *win, widget_t *view) {
    if (!view) return;
    su.row = list_row(view, "system_display", su_open, 0);
    widget_on(su.row, EVT_DESTROY, su_row_gone, su.row);
    su_text();
    widget_on(win, EVT_WINDOW_FOREGROUND, su_shown, 0);
}
