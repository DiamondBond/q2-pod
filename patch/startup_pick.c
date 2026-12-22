/* System → Appearance → Startup Screen's picker (settings.c ringnav_display, as Shortcut's):
 * Default, then the card's MP4 clips in bootanimations by file name, the one in use ticked. A clip
 * past the limits (startup_fits) is refused with a toast as it is picked; one within them is copied
 * as it is (busybox cp) into the slot BOOT_GIF does not name, as BOOT_CLIP_FILE, and S90play plays
 * it at its own rate, turned a quarter clockwise as the splash is stored (build.py BOOT_PLAY_CLIP).
 * A UI timer watches the child (startup_poll): once the copy is whole a second child, busybox sync,
 * puts it on flash; then BOOT_GIF names the slot and the clip (blob_io: a .tmp, fsync, rename) and
 * the other slot goes. Default removes BOOT_GIF, then both slots. A slot saved before this holds a
 * GIF (BOOT_GIF_FILE) or JPEG frames (001.jpg on), which S90play still plays and slot_clear
 * removes. ponytail: the card file is read twice, by the check and by cp, so a file changed between
 * them is copied unchecked, killed past SP_CLIP_MAX; the boot's ffmpeg plays whatever it holds,
 * cropped to the screen and cut at the boot's bound. */
#include "navigation.h"

#define SP_DIR "/mnt/mmc/bootanimations"
#define SP_ROWS 32
#define SP_NAME 96
#define SP_CLIP_MAX (1u << 20)
/* one column past the screen's 375, which fbdev leaves out: H.264's 4:2:0 sizes are even */
#define SP_W 376
#define SP_H 320
#define SP_FPS 25 /* on average, and BOOT_CLIP_S seconds in all */
/* the JPEG frames a slot held before (001.jpg to 046.jpg), removed with it */
#define SP_FRAMES 46
/* /mnt/data's room (17.7 MB in all) for a copied clip beside the other slot's: theme_pick.c's 2 */
#define SP_ROOM_MB 5
/* cp's time, killed past it; sync's is FF_WAIT_MS */
#define SP_WAIT_MS 30000
#define SP_POLL_MS 100

enum { SP_IDLE, SP_COPY, SP_SYNC };
static struct {
    char names[SP_ROWS][SP_NAME]; /* the rows' clips, a row's ctx its place (-1 Default) */
    char name[SP_NAME];           /* the job's clip, for BOOT_GIF */
    unsigned timer, at;           /* the job's poll; when its child started, or was killed */
    int step, pid, killed, big;   /* big: the copy passed SP_CLIP_MAX, said as its own failure */
    char slot;                    /* the job's slot, 'a' or 'b' */
} sp __attribute__((section(".scratch")));

static unsigned be32(const unsigned char *b) {
    return (unsigned)b[0] << 24 | (unsigned)b[1] << 16 | (unsigned)b[2] << 8 | b[3];
}

/* The first MP4 box path names under [b, *end), four letters a level: its content, *end where that
 * ends. 0 when it isn't there, or a box before it runs past its parent. */
static const unsigned char *box(const unsigned char *b, const unsigned char **end,
                                const char *path) {
    for (; *path; path += 4) {
        for (;; b += be32(b) == 1 ? be32(b + 12) : be32(b)) {
            unsigned left = (unsigned)(*end - b), head = 8;
            if (left < 8) return 0;
            unsigned size = be32(b);
            if (size == 1) { /* 64 bits */
                if (left < 16 || be32(b + 8)) return 0;
                size = be32(b + 12), head = 16;
            } else if (!size) /* to the end */
                size = left;
            if (size < head || size > left) return 0;
            if (memcmp(b + 4, path, 4)) {
                if (size == left) return 0;
                continue;
            }
            *end = b + size, b += head;
            break;
        }
    }
    return b;
}

/* The video track in [t, end): H.264 in 8-bit 4:2:0, SP_W x SP_H, up to SP_FPS and BOOT_CLIP_S. */
static int track_fits(const unsigned char *t, const unsigned char *end) {
    const unsigned char *e = end, *b = box(t, &e, "mdiamdhd");
    if (!b || e - b < 16 || (b[0] && e - b < 24)) return 0;
    /* a second's units; version 1's times are 64 bits */
    unsigned scale = be32(b + (b[0] ? 20 : 12));
    e = end, b = box(t, &e, "mdiaminfstblstsd");
    if (!b || e - b < 8 || be32(b + 4) != 1) return 0;
    b = box(b + 8, &e, "avc1");
    if (!b || e - b < 78 || (b[24] << 8 | b[25]) != SP_W || (b[26] << 8 | b[27]) != SP_H) return 0;
    b = box(b + 78, &e, "avcC");
    if (!b || e - b < 2 || (b[1] != 66 && b[1] != 77 && b[1] != 100)) /* Baseline, Main, High */
        return 0;
    e = end, b = box(t, &e, "mdiaminfstblstts");
    if (!b || e - b < 8) return 0;
    unsigned n = be32(b + 4), frames = 0;
    unsigned long long units = 0;
    if (n > (unsigned)(e - b - 8) / 8) return 0;
    for (b += 8; n--; b += 8) { /* so many frames, each so many units */
        unsigned k = be32(b);
        if (k > SP_FPS * BOOT_CLIP_S - frames) return 0;
        frames += k, units += (unsigned long long)k * be32(b + 4);
    }
    return frames && scale && units <= (unsigned long long)scale * BOOT_CLIP_S &&
           (unsigned long long)frames * scale <= units * SP_FPS;
}

/* A clip the picker takes: an MP4 whole to its mdat's end, with one video track, which fits, no
 * sound, and no more of it in fragments (mvex), which stts doesn't count. ponytail: the header is
 * believed, so a clip whose frames are damaged or not what it says is copied; the boot's ffmpeg
 * shows what it can and is cut at the boot's bound. */
static int startup_fits(const unsigned char *b, unsigned n) {
    const unsigned char *end = b + n, *e = end;
    if (!box(b, &e, "mdat")) return 0;
    const unsigned char *t = box(b, &end, "moov"), *next;
    int video = 0;
    e = end;
    if (t && box(t, &e, "mvex")) return 0;
    for (; t && (e = end, next = box(t, &e, "trak")); t = e) {
        const unsigned char *he = e, *h = box(next, &he, "mdiahdlr");
        if (!h || he - h < 12 || !memcmp(h + 8, "soun", 4)) return 0;
        if (!memcmp(h + 8, "vide", 4) && (video++ || !track_fits(next, e))) return 0;
    }
    return video;
}

static void slot_clear(char s) {
    char path[48];
    for (int k = 1; k <= SP_FRAMES; ++k)
        tk_snprintf(path, sizeof path, BOOT_GIF "-%c/%03d.jpg", s, k), unlink(path);
    tk_snprintf(path, sizeof path, BOOT_GIF "-%c/" BOOT_GIF_FILE, s), unlink(path);
    tk_snprintf(path, sizeof path, BOOT_GIF "-%c/" BOOT_CLIP_FILE, s), unlink(path);
}
/* Slot s's clip: 1 when it is there, 0 when it isn't (or is empty), -1 past SP_CLIP_MAX. */
static int slot_clip(char s) {
    char path[48];
    tk_snprintf(path, sizeof path, BOOT_GIF "-%c/" BOOT_CLIP_FILE, s);
    long size = file_size(path);
    return size > (long)SP_CLIP_MAX ? -1 : size > 0;
}

/* The slot BOOT_GIF names, 0 for none, '?' when it's there but can't be read; its file's name into
 * name (SP_NAME), when given. */
static char mark_slot(char *name) {
    unsigned n = 0;
    char *b = read_all(BOOT_GIF, SP_NAME + 1, &n), s = 0;
    if (b && n >= 2 && (b[0] == 'a' || b[0] == 'b') && b[1] == '\n') s = b[0];
    if (name) tk_snprintf(name, SP_NAME, "%s", s ? b + 2 : "");
    free(b);
    return b || access(BOOT_GIF, 0) ? s : '?';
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

/* The job's child, every SP_POLL_MS: cp, then sync, then BOOT_GIF. A child past its time is
 * killed; one not dead FF_GRACE_MS after is given up unreaped, as ff_reap gives one up. */
static int startup_poll(const void *unused) {
    if (sp.step == SP_IDLE) return 0;                  /* again inside the toast's loop */
    int status = 0, got = waitpid(sp.pid, &status, 1); /* WNOHANG */
    unsigned ran = time_now_ms() - sp.at;
    if (!got || (got < 0 && *__errno_location() == 4)) { /* running, or EINTR */
        if (sp.killed && ran >= FF_GRACE_MS) return startup_end(0);
        /* a copy past SP_CLIP_MAX (a card file that grew after the check) is killed at once */
        if (!sp.killed && sp.step == SP_COPY && slot_clip(sp.slot) < 0) sp.big = 1;
        if (!sp.killed && (sp.big || ran >= (sp.step == SP_COPY ? SP_WAIT_MS : FF_WAIT_MS)))
            chapter_kill(sp.pid, 9), sp.killed = 1, sp.at = time_now_ms();
        return 8; /* RET_REPEAT */
    }
    int ok = got == sp.pid && !status && !sp.killed;
    if (ok && sp.step == SP_COPY) {
        int kept = slot_clip(sp.slot), pid = kept > 0 ? fork() : -1;
        sp.big = kept < 0;
        if (!pid) {
            execl("/bin/sync", "sync", (char *)0);
            child_exit(127);
        }
        if (pid > 0) return sp.step = SP_SYNC, sp.pid = pid, sp.at = time_now_ms(), 8;
        ok = 0;
    }
    char mark[2 + SP_NAME];
    int n = tk_snprintf(mark, sizeof mark, "%c\n%s", sp.slot, sp.name);
    return startup_end(ok && blob_io(BOOT_GIF, BOOT_GIF ".tmp", mark, (unsigned)n, 1));
}

static int startup_copy(const char *name) {
    char path[sizeof SP_DIR + SP_NAME], out[48];
    unsigned n = 0;
    tk_snprintf(path, sizeof path, SP_DIR "/%s", name);
    unsigned char *b = read_all(path, SP_CLIP_MAX, &n);
    int fits = b && startup_fits(b, n);
    free(b);
    if (!fits)
        return toast(tr("Startup clip must be H.264 MP4, 376x320, up to 1 MB, 5 s and 25 fps, no "
                        "sound")),
               0;
    char used = mark_slot(0);
    if (used == '?') return toast(tr("Could not save startup animation")), 0;
    sp.slot = used == 'a' ? 'b' : 'a';
    slot_clear(sp.slot); /* a cut job's, before the room is counted */
    if (!card_room("/mnt/data", SP_ROOM_MB, 0))
        return toast(tr("Not enough room for the startup animation")), 0;
    tk_snprintf(out, sizeof out, BOOT_GIF "-%c", sp.slot), mkdir(out, 0755);
    tk_snprintf(out, sizeof out, BOOT_GIF "-%c/" BOOT_CLIP_FILE, sp.slot);
    char *const args[] = { "/bin/cp", path, out, 0 };
    int pid = fork();
    if (!pid) {
        child_oom_first();
        chapter_execv(args[0], args);
        child_exit(127);
    }
    if (pid < 0) return toast(tr("Could not save startup animation")), 0;
    sp.step = SP_COPY, sp.pid = pid, sp.killed = sp.big = 0, sp.at = time_now_ms();
    tk_snprintf(sp.name, sizeof sp.name, "%s", name);
    rearm(&sp.timer, startup_poll, SP_POLL_MS);
    if (!sp.timer) { /* as coverflow_land.c ends its job: no poll, so none to end this one */
        startup_card_away();
        return toast(tr("Could not save startup animation")), 0;
    }
    return 1;
}

/* A row's press: Default, or a clip to copy; either goes back as Shortcut's does. */
static int startup_pick(void *ctx, event_t *event) {
    int k = (int)(long)ctx;
    if (sp.step) return toast(tr("Preparing startup animation")), 0;
    /* Default: BOOT_GIF first, as a save names its slot last; the frames only once it's gone */
    if (k < 0) {
        if (unlink(BOOT_GIF) && *__errno_location() != 2) /* ENOENT: none was set */
            return toast(tr("Could not save startup animation")), 0;
        slot_clear('a'), slot_clear('b');
    } else if (!startup_copy(sp.names[k]))
        return 0;
    navigator_back();
    return 0;
}

static int by_name(const void *a, const void *b) { return strcasecmp(a, b); }

/* A file the picker lists: an .mp4, not hidden, a name BOOT_GIF's line can keep. */
static int listed(const char *name) {
    const char *dot = strrchr(name, '.');
    return name[0] != '.' && dot && !strcasecmp(dot, ".mp4") && !strrchr(name, '\n') &&
           strlen(name) < SP_NAME;
}

/* Appearance's Startup Screen row shows while there is a pick: a clip in the card's folder, or one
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
    /* an orphaned cp's clip (demo ended mid-job) sits in the slot nobody names. ponytail: an
     * orphan still running refills it until the next page open */
    if (sp.step == SP_IDLE && mark != '?') {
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
