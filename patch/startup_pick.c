/* System → Appearance → Startup Screen's picker (settings.c ringnav_display, as Shortcut's):
 * Default, then the card's GIFs in bootanimations by file name, the one in use ticked. A GIF past
 * the limits (startup_scan) is refused with a toast as it is picked. One of the screen's size
 * that the Q2 can keep (SP_GIF_MAX) is copied as it is (busybox cp) into the slot BOOT_GIF does not
 * name, as SP_GIF; any other is stretched to 375x320 by two ffmpeg runs (SP_PALETTE: one palette
 * for the whole GIF, then SP_CONVERT: each frame through it, as a GIF), and S90play plays the
 * slot's GIF at its own rate, turned a quarter clockwise as the splash is stored (build.py
 * BOOT_PLAY_GIF). A UI timer watches each child (startup_poll): once the GIF is whole a second
 * child, busybox sync, puts it on flash; then BOOT_GIF names the slot and the GIF (blob_io: a .tmp,
 * fsync, rename) and the other slot goes. The card's GIF is never written: a stretched one is kept
 * only on the Q2. Default removes BOOT_GIF, then both slots. A slot saved before this holds JPEG
 * frames (001.jpg on), which S90play still plays and slot_clear removes.
 * ponytail: the card file is read twice, by the check and by cp or ffmpeg, so a file changed
 * between them is taken unchecked, killed past SP_GIF_MAX; the boot's ffmpeg plays whatever it
 * holds, cropped to the screen and cut at the boot's bound. */
#include "navigation.h"

#define SP_DIR "/mnt/mmc/bootanimations"
#define SP_ROWS 32
#define SP_NAME 96
/* The card's GIF: read by the check a few bytes at a time (never whole), by ffmpeg as it goes */
#define SP_SRC_MAX (15u << 20)
/* and each side of its screen, which bounds ffmpeg's frames (1280x1280 is 6.5 MB a frame) */
#define SP_SIDE_MAX 1280
/* The slot's GIF, on /mnt/data (17.7 MB in all, beside the themes and the database): a copy at the
 * screen's size up to this, and a stretched one cut at it. The boot's ffmpeg streams it, so its
 * size costs flash, not the boot's RAM. */
#define SP_GIF_MAX (6u << 20)
#define SP_W 375
#define SP_H 320
#define SP_CS BOOT_GIF_CS    /* 6 s in all, in a GIF's hundredths */
#define SP_GIF BOOT_GIF_FILE /* the slot's copy, which BOOT_PLAY_GIF plays */
#define SP_PAL "pal.png"     /* SP_PALETTE's 16x16 palette, beside it while SP_CONVERT runs */
/* the JPEG frames a slot held before (001.jpg to 046.jpg), removed with it */
#define SP_FRAMES 46
/* /mnt/data's room for the slot's GIF (SP_GIF_MAX) and palette beside an old slot's */
#define SP_ROOM_MB 7
/* cp's time, killed past it; each ffmpeg run's, a 15 MB GIF decoded once a run; sync's is
 * FF_WAIT_MS. ponytail: 180 s is a guess until a Q2 times a large GIF */
#define SP_WAIT_MS 30000
#define SP_FF_MS 180000
#define SP_POLL_MS 100

enum { SP_IDLE, SP_CONVERT, SP_SYNC, SP_PALETTE };
static struct {
    char names[SP_ROWS][SP_NAME]; /* the rows' GIFs, a row's ctx its place (-1 Default) */
    char name[SP_NAME];           /* the job's GIF, for BOOT_GIF */
    unsigned timer, at;           /* the job's poll; when its child started, or was killed */
    int step, pid, killed, big;   /* big: the GIF passed SP_GIF_MAX, said as its own failure */
    int ff;                       /* SP_CONVERT is ffmpeg, not cp */
    char slot;                    /* the job's slot, 'a' or 'b' */
} sp __attribute__((section(".scratch")));

/* n bytes at f's cursor into b: 1 when all came */
static int rd(void *f, void *b, unsigned n) { return fread(b, 1, n, f) == n; }

/* The sub-blocks at f's cursor, past their terminator: 0 when they run off the file's end (a seek
 * past it reads nothing after). */
static int skip_blocks(void *f) {
    for (unsigned char k;;) {
        if (!rd(f, &k, 1)) return 0;
        if (!k) return 1;
        if (fseek(f, k, 1)) return 0; /* SEEK_CUR */
    }
}

/* A GIF the picker takes, read from f's start: whole to its trailer, a screen of 1 to SP_SIDE_MAX
 * a side (into *sw, *sh), every frame in it, SP_CS in all. A delay under 2 hundredths reads as 10,
 * and a frame without a graphic control of its own is 10, as ffmpeg's GIF reader resets the delay
 * after each frame. Any rate passes: the boot drops frames that come sooner than 1/30 s (build.py
 * BOOT_PLAY_GIF). Only headers are read; image data and colour tables are seeked past. */
static int gif_scan(void *f, unsigned *sw, unsigned *sh) {
    unsigned char b[9];
    if (!rd(f, b, 6) || (memcmp(b, "GIF87a", 6) && memcmp(b, "GIF89a", 6)) || !rd(f, b, 7))
        return 0;
    unsigned W = b[0] | b[1] << 8, H = b[2] | b[3] << 8, frames = 0, total = 0, delay = 10;
    if (!W || !H || W > SP_SIDE_MAX || H > SP_SIDE_MAX) return 0;
    *sw = W, *sh = H;
    if (b[4] & 0x80 && fseek(f, 3L << ((b[4] & 7) + 1), 1)) return 0; /* the global colour table */
    for (unsigned char c;;) {
        if (!rd(f, &c, 1)) return 0;
        if (c == 0x3b) return frames > 0;
        if (c == 0x21) { /* an extension: a graphic control's delay, the others passed */
            if (!rd(f, b, 2)) return 0; /* its label, its first sub-block's size */
            if (!b[1]) continue;
            if (b[0] == 0xf9 && b[1] == 4) {
                if (!rd(f, b + 2, 4)) return 0;
                delay = b[3] | b[4] << 8;
            } else if (fseek(f, b[1], 1))
                return 0;
            if (!skip_blocks(f)) return 0;
            continue;
        }
        if (c != 0x2c || !rd(f, b, 9)) return 0;
        unsigned x = b[0] | b[1] << 8, y = b[2] | b[3] << 8, w = b[4] | b[5] << 8,
                 h = b[6] | b[7] << 8;
        if (!w || !h || x + w > W || y + h > H) return 0;
        if (b[8] & 0x80 && fseek(f, 3L << ((b[8] & 7) + 1), 1)) return 0; /* a local colour table */
        if (!rd(f, b, 1) || !skip_blocks(f)) return 0; /* the LZW code size, the image data */
        unsigned shown = delay < 2 ? 10 : delay;
        delay = 10;
        if ((total += shown) > SP_CS) return 0;
        ++frames;
    }
}

/* path's GIF, as gif_scan takes it */
static int startup_scan(const char *path, unsigned *sw, unsigned *sh) {
    void *f = fopen(path, "rb");
    int ok = f && gif_scan(f, sw, sh);
    if (f) fclose(f);
    return ok;
}

/* Slot s's folder; with frame > 0 an old JPEG frame of it, -1 its GIF, -2 its palette. */
static void slot_path(char *out, unsigned size, char s, int frame) {
    if (frame > 0)
        tk_snprintf(out, size, BOOT_GIF "-%c/%03d.jpg", s, frame);
    else if (frame < 0)
        tk_snprintf(out, size, BOOT_GIF "-%c/%s", s, frame == -1 ? SP_GIF : SP_PAL);
    else
        tk_snprintf(out, size, BOOT_GIF "-%c", s);
}
static void slot_clear(char s) {
    char path[48];
    for (int k = -2; k <= SP_FRAMES; ++k)
        if (k) slot_path(path, sizeof path, s, k), unlink(path);
}
/* Slot s's GIF: 1 when it is there, 0 when it isn't (or is empty), -1 past SP_GIF_MAX. */
static int slot_gif(char s) {
    char path[48];
    slot_path(path, sizeof path, s, -1);
    long size = file_size(path);
    return size > (long)SP_GIF_MAX ? -1 : size > 0;
}

/* The slot BOOT_GIF names, 0 for none; its GIF's name into name (SP_NAME), when given. */
static char mark_slot(char *name) {
    unsigned n = 0;
    char *b = read_all(BOOT_GIF, SP_NAME + 1, &n), s = 0;
    if (b && n >= 2 && (b[0] == 'a' || b[0] == 'b') && b[1] == '\n') s = b[0];
    if (name) tk_snprintf(name, SP_NAME, "%s", s ? b + 2 : "");
    free(b);
    return s;
}

/* USB mode (navigation.c ringnav_usbmode, where the card's other jobs end): the job ends before
 * the card goes, its child killed and waited for, up to FF_GRACE_MS, its slot cleared, no toast. */
void startup_card_away(void) {
    if (sp.step == SP_IDLE) return;
    int pid = sp.pid, status;
    chapter_kill(pid, 9);
    stop_timer(&sp.timer);
    sp.step = SP_IDLE, sp.pid = 0;
    /* as bt_handover.c's grace: a kill is not death. ponytail: uninterruptible I/O can outlast
     * FF_GRACE_MS, as in ff_reap; the child is then left, a zombie once its I/O ends */
    for (unsigned n = 0; n < FF_GRACE_MS / 20; ++n) {
        int got = waitpid(pid, &status, 1); /* WNOHANG */
        if (got == pid || (got < 0 && *__errno_location() != 4))
            break; /* reaped, or none to reap */
        sleep_ms(20);
    }
    slot_clear(sp.slot);
}

static int startup_end(int ok) {
    static const char *const said[] = { N_("Could not save startup animation"),
                                        N_("Startup animation saved"),
                                        N_("Startup animation is too large") };
    char s = sp.slot;
    sp.step = SP_IDLE, sp.pid = 0, sp.timer = 0; /* first: the toast's loop polls again */
    slot_clear(ok ? (s == 'a' ? 'b' : 'a') : s);
    /* The toast, under durations_poll's conditions: AWTK's nested loops quit newest first, so a
     * toast over a closing dialog would take its quit. A skipped toast is not queued. */
    if (!navigator_window_is_exist("updatemusic_dialog") &&
        !navigator_window_is_exist("usbmode_page") && usable() && !g_poweroff_state && !st.toasts &&
        !pointer_down())
        toast(tr(said[ok ? 1 : sp.big ? 2 : 0]));
    return 0;
}

/* A child running args, first in line for the OOM killer: its pid, or -1 */
static int spawn(char *const args[]) {
    int pid = fork();
    if (!pid) {
        child_oom_first();
        chapter_execv(args[0], args);
        child_exit(127);
    }
    return pid;
}

/* SP_CONVERT's filter: each frame stretched, then mapped to SP_PALETTE's palette */
#define SP_STRETCH                                                                                 \
    "[0:v]scale=375:320:flags=bilinear[s];[s][1:v]paletteuse=dither=bayer:diff_mode=rectangle"

/* SP_PALETTE and SP_CONVERT's ffmpeg on the card's GIF: the palette of every frame stretched to the
 * screen, or with pal those frames through it into the slot's GIF. One thread, the file read as it
 * goes (palettegen keeps counts of colours, paletteuse one frame); -t cuts a file changed since the
 * check at SP_CS. bayer dithers each frame on its own, so a still part stays still. */
static int ffmpeg_run(int pal) {
    char src[sizeof SP_DIR + SP_NAME], gif[48], png[48];
    tk_snprintf(src, sizeof src, SP_DIR "/%s", sp.name);
    slot_path(gif, sizeof gif, sp.slot, -1), slot_path(png, sizeof png, sp.slot, -2);
    char *const first[] = { "/usr/bin/ffmpeg",
                            "-nostdin",
                            "-v",
                            "quiet",
                            "-threads",
                            "1",
                            "-f",
                            "gif",
                            "-i",
                            src,
                            "-t",
                            "6",
                            "-vf",
                            "scale=375:320:flags=bilinear,palettegen",
                            "-frames:v",
                            "1",
                            "-y",
                            png,
                            0 };
    char *const second[] = { "/usr/bin/ffmpeg",
                             "-nostdin",
                             "-v",
                             "quiet",
                             "-threads",
                             "1",
                             "-f",
                             "gif",
                             "-i",
                             src,
                             "-i",
                             png,
                             "-t",
                             "6",
                             "-lavfi",
                             SP_STRETCH,
                             "-f",
                             "gif",
                             "-y",
                             gif,
                             0 };
    _Static_assert(SP_W == 375 && SP_H == 320 && SP_CS == 600, "scale=375:320, -t 6");
    int pid = spawn(pal ? second : first);
    if (pid > 0) sp.step = pal ? SP_CONVERT : SP_PALETTE, sp.pid = pid, sp.at = time_now_ms();
    return pid > 0;
}

/* The job's child, every SP_POLL_MS: cp, or ffmpeg twice, then sync, then BOOT_GIF. A child past
 * its time is killed; one not dead FF_GRACE_MS after is given up unreaped, as ff_reap gives one
 * up. */
static int startup_poll(const void *unused) {
    if (sp.step == SP_IDLE) return 0;                  /* again inside the toast's loop */
    int status = 0, got = waitpid(sp.pid, &status, 1); /* WNOHANG */
    unsigned ran = time_now_ms() - sp.at;
    if (!got || (got < 0 && *__errno_location() == 4)) { /* running, or EINTR */
        if (sp.killed && ran >= FF_GRACE_MS) return startup_end(0);
        /* a GIF past SP_GIF_MAX (a card file that grew after the check, a stretch that came out
         * too large) is killed at once */
        if (!sp.killed && sp.step == SP_CONVERT && slot_gif(sp.slot) < 0) sp.big = 1;
        unsigned limit = sp.step == SP_SYNC                                          ? FF_WAIT_MS
                         : sp.step == SP_PALETTE || (sp.step == SP_CONVERT && sp.ff) ? SP_FF_MS
                                                                                     : SP_WAIT_MS;
        if (!sp.killed && (sp.big || ran >= limit))
            chapter_kill(sp.pid, 9), sp.killed = 1, sp.at = time_now_ms();
        return 8; /* RET_REPEAT */
    }
    int ok = got == sp.pid && !status && !sp.killed;
    char path[48];
    if (sp.step == SP_PALETTE) {
        slot_path(path, sizeof path, sp.slot, -2);
        if (ok && file_size(path) > 0 && ffmpeg_run(1)) return 8;
        return startup_end(0);
    }
    if (sp.step == SP_CONVERT) {
        if (sp.ff) slot_path(path, sizeof path, sp.slot, -2), unlink(path); /* the palette's done */
        int kept = ok ? slot_gif(sp.slot) : 0, pid = kept > 0 ? fork() : -1;
        sp.big = sp.big || kept < 0;
        if (!pid) {
            execl("/bin/sync", "sync", (char *)0);
            child_exit(127);
        }
        if (pid > 0) return sp.step = SP_SYNC, sp.pid = pid, sp.at = time_now_ms(), 8;
        return startup_end(0);
    }
    char mark[2 + SP_NAME];
    int n = tk_snprintf(mark, sizeof mark, "%c\n%s", sp.slot, sp.name);
    return startup_end(ok && blob_io(BOOT_GIF, BOOT_GIF ".tmp", mark, (unsigned)n, 1));
}

static int startup_convert(const char *name) {
    char path[sizeof SP_DIR + SP_NAME], dir[48], out[64];
    unsigned w = 0, h = 0;
    tk_snprintf(path, sizeof path, SP_DIR "/%s", name);
    long size = file_size(path);
    if (size <= 0 || size > (long)SP_SRC_MAX || !startup_scan(path, &w, &h))
        return toast(tr("Startup GIF must be up to 15 MB, 1280x1280 and 6 s")), 0;
    sp.slot = mark_slot(0) == 'a' ? 'b' : 'a';
    slot_clear(sp.slot); /* a cut job's, before the room is counted */
    if (!card_room("/mnt/data", SP_ROOM_MB, 0))
        return toast(tr("Not enough room for the startup animation")), 0;
    slot_path(dir, sizeof dir, sp.slot, 0);
    mkdir(dir, 0755);
    tk_snprintf(sp.name, sizeof sp.name, "%s", name);
    sp.killed = sp.big = 0;
    sp.ff = w != SP_W || h != SP_H || size > (long)SP_GIF_MAX; /* else copied as it is */
    int started;
    if (sp.ff)
        started = ffmpeg_run(0);
    else {
        tk_snprintf(out, sizeof out, "%s/%s", dir, SP_GIF);
        char *const args[] = { "/bin/cp", path, out, 0 };
        int pid = spawn(args);
        if ((started = pid > 0)) sp.step = SP_CONVERT, sp.pid = pid, sp.at = time_now_ms();
    }
    if (!started) return toast(tr("Could not save startup animation")), 0;
    rearm(&sp.timer, startup_poll, SP_POLL_MS);
    if (!sp.timer) { /* as coverflow_land.c ends its job: no poll, so none to end this one */
        startup_card_away();
        return toast(tr("Could not save startup animation")), 0;
    }
    return 1;
}

/* A row's press: Default, or a GIF to convert; either goes back as Shortcut's does. */
static int startup_pick(void *ctx, event_t *event) {
    int k = (int)(long)ctx;
    if (sp.step) return toast(tr("Preparing startup animation")), 0;
    /* Default: BOOT_GIF first, as a save names its slot last; the frames only once it's gone */
    if (k < 0) {
        if (unlink(BOOT_GIF) && *__errno_location() != 2) /* ENOENT: none was set */
            return toast(tr("Could not save startup animation")), 0;
        slot_clear('a'), slot_clear('b');
    } else if (!startup_convert(sp.names[k]))
        return 0;
    navigator_back();
    return 0;
}

static int by_name(const void *a, const void *b) { return strcasecmp(a, b); }

/* A file the picker lists: a .gif, not hidden, a name BOOT_GIF's line can keep. */
static int listed(const char *name) {
    const char *dot = strrchr(name, '.');
    return name[0] != '.' && dot && !strcasecmp(dot, ".gif") && !strrchr(name, '\n') &&
           strlen(name) < SP_NAME;
}

/* Appearance's Startup Screen row shows while there is a pick: a GIF in the card's folder, or one
 * in use, which Default takes away. */
int startup_offered(void) {
    if (mark_slot(0)) return 1;
    int found = 0;
    void *d = opendir(SP_DIR);
    for (struct dirent *e; d && !found && (e = readdir(d));) found = listed(e->d_name);
    if (d) closedir(d);
    return found;
}

void startup_rows(widget_t *view) {
    char in_use[SP_NAME], mark = mark_slot(in_use);
    int on = mark != 0, k = 0;
    /* an orphaned cp's GIF (demo ended mid-job) sits in the slot nobody names. ponytail: an
     * orphan still running refills it until the next page open */
    if (sp.step == SP_IDLE) {
        if (mark != 'a') slot_clear('a');
        if (mark != 'b') slot_clear('b');
    }
    void *d = opendir(SP_DIR);
    for (struct dirent *e; d && k < SP_ROWS && (e = readdir(d));) {
        if (!listed(e->d_name)) continue;
        tk_snprintf(sp.names[k++], SP_NAME, "%s", e->d_name);
    }
    if (d) closedir(d);
    qsort(sp.names, (unsigned)k, SP_NAME, by_name);
    pick_row(view, !on, tr("Default"), startup_pick, -1);
    for (int i = 0; i < k; ++i)
        pick_row(view, on && !strcmp(sp.names[i], in_use), sp.names[i], startup_pick, i);
}
