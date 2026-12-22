/* Startup Screen lists the card's MP4 clips in bootanimations and Default. One child writes the
 * checked bytes to the unused slot and syncs them. Only then does startup_poll publish the
 * slot and file name in BOOT_GIF and retire the previous animation. S90play (tools/build.py)
 * still plays a GIF or JPEG frames saved by older firmware. */
#include "navigation.h"
#include "card_paths.h"

#define SP_DIR "/mnt/mmc/bootanimations"
#define SP_ROWS 32
#define SP_NAME 96
#define SP_CLIP_MAX (1u << 20)
/* one column past the screen's 375, which fbdev leaves out: H.264's 4:2:0 sizes are even */
#define SP_W 376
#define SP_H 320
#define SP_FPS 25
/* the JPEG frames a slot held before (001.jpg to 046.jpg), removed with it */
#define SP_FRAMES 46
/* /mnt/data's room (17.7 MB in all) for a copied clip beside the other slot's: theme_pick.c's 2 */
#define SP_ROOM_MB 5
#define SP_WAIT_MS 30000
#define SP_POLL_MS 100

static struct {
    char names[SP_ROWS][SP_NAME]; /* the rows' clips, a row's ctx its place (-1 Default) */
    char name[SP_NAME];           /* the job's clip, for BOOT_GIF */
    unsigned timer, at;           /* the job's poll; when its child started, or was killed */
    int pid, killed;              /* pid is zero between picks */
    char slot;                    /* the job's slot, 'a' or 'b' */
} sp __attribute__((section(".scratch")));

static unsigned be32(const unsigned char *b) {
    return (unsigned)b[0] << 24 | (unsigned)b[1] << 16 | (unsigned)b[2] << 8 | b[3];
}

/* Follow four-byte box names (e.g. "mdiamdhd") within [b, *end). Return the payload and set
 * *end to its limit. A missing box or one extending past its parent fails the lookup. */
static const unsigned char *box(const unsigned char *b, const unsigned char **end,
                                const char *path) {
    for (; *path; path += 4) {
        for (;;) {
            unsigned left = (unsigned)(*end - b), head = 8;
            if (left < 8) return 0;
            unsigned size = be32(b);
            if (size == 1) { /* 64 bits */
                if (left < 16 || be32(b + 8)) return 0;
                size = be32(b + 12), head = 16;
            } else if (!size) /* to the end */
                size = left;
            if (size < head || size > left) return 0;
            if (!memcmp(b + 4, path, 4)) {
                *end = b + size;
                b += head;
                break;
            }
            b += size;
        }
    }
    return b;
}

/* Both the movie (mvhd) and media (mdhd) put their timescale after two timestamps. */
static unsigned timescale(const unsigned char *b, const unsigned char *end, const char *path) {
    b = box(b, &end, path);
    if (!b || end - b < 16 || b[0] > 1 || (b[0] && end - b < 24)) return 0;
    return be32(b + (b[0] ? 20 : 12));
}

static int track_fits(const unsigned char *t, const unsigned char *end, unsigned movie_scale) {
    /* Edits can replay the same samples. Count their duration in movie time, including gaps. */
    const unsigned char *e = end, *b = box(t, &e, "edtselst");
    if (b) {
        if (e - b < 8 || b[0] > 1) return 0;
        unsigned edits = be32(b + 4), stride = b[0] ? 20 : 12;
        if (edits > (unsigned)(e - b - 8) / stride) return 0;
        unsigned long long left = (unsigned long long)movie_scale * BOOT_CLIP_S;
        for (b += 8; edits--; b += stride) {
            unsigned long long duration = be32(b);
            if (stride == 20) duration = duration << 32 | be32(b + 4);
            if (!duration || duration > left) return 0;
            left -= duration;
        }
    }

    unsigned scale = timescale(t, end, "mdiamdhd");
    t = box(t, &end, "mdiaminfstbl");
    if (!scale || !t) return 0;
    e = end, b = box(t, &e, "stsd");
    if (!b || e - b < 8 || be32(b + 4) != 1) return 0;
    b = box(b + 8, &e, "avc1");
    if (!b || e - b < 78 || (b[24] << 8 | b[25]) != SP_W || (b[26] << 8 | b[27]) != SP_H) return 0;
    b = box(b + 78, &e, "avcC");
    if (!b || e - b < 2 || (b[1] != 66 && b[1] != 77 && b[1] != 100)) /* Baseline, Main, High */
        return 0;
    /* Check every run of samples. A slow ending mustn't hide a burst above SP_FPS. */
    e = end, b = box(t, &e, "stts");
    if (!b || e - b < 8) return 0;
    unsigned n = be32(b + 4);
    if (!n || n > (unsigned)(e - b - 8) / 8) return 0;
    unsigned long long units = 0;
    for (b += 8; n--; b += 8) {
        unsigned k = be32(b), delta = be32(b + 4);
        if (!k || k > SP_FPS * BOOT_CLIP_S || (unsigned long long)delta * SP_FPS < scale) return 0;
        units += (unsigned long long)k * delta;
        if (units > (unsigned long long)scale * BOOT_CLIP_S) return 0;
    }
    return 1;
}

/* Require one video track and no audio. Reject fragments because stts omits their samples.
 * ponytail: the picker trusts the header. The boot timeout bounds FFmpeg on damaged frames. */
static int startup_fits(const unsigned char *b, unsigned n) {
    const unsigned char *end = b + n, *e = end;
    const unsigned char *data = box(b, &e, "mdat");
    if (!data || data == e) return 0;
    const unsigned char *t = box(b, &end, "moov");
    if (!t) return 0;
    unsigned scale = timescale(t, end, "mvhd");
    e = end;
    if (!scale || box(t, &e, "mvex")) return 0;
    int video = 0;
    while (t < end) {
        e = end;
        const unsigned char *track = box(t, &e, "trak");
        if (!track) break;
        t = e;
        const unsigned char *h = box(track, &e, "mdiahdlr");
        if (!h || e - h < 12 || !memcmp(h + 8, "soun", 4)) return 0;
        if (memcmp(h + 8, "vide", 4)) continue;
        if (video || !track_fits(track, t, scale)) return 0;
        video = 1;
    }
    return video;
}

static int discard(const char *path) {
    return !unlink(path) || *__errno_location() == 2; /* ENOENT */
}

/* S90play looks for the older formats first. Never reuse a slot we couldn't clear. */
static int slot_clear(char s) {
    char path[48];
    int ok = 1;
    for (int k = 1; k <= SP_FRAMES; ++k) {
        tk_snprintf(path, sizeof path, BOOT_GIF "-%c/%03d.jpg", s, k);
        if (!discard(path)) ok = 0;
    }
    tk_snprintf(path, sizeof path, BOOT_GIF "-%c/" BOOT_GIF_FILE, s);
    if (!discard(path)) ok = 0;
    tk_snprintf(path, sizeof path, BOOT_GIF "-%c/" BOOT_CLIP_FILE, s);
    return discard(path) && ok;
}

/* Return the selected slot, 0 for none or '?' when a read error could hide a selection. */
static char mark_slot(char *name) {
    unsigned n = 0;
    char *b = read_all(BOOT_GIF, SP_NAME + 1, &n), s = 0;
    if (b && n >= 2 && (b[0] == 'a' || b[0] == 'b') && b[1] == '\n') s = b[0];
    if (name) tk_snprintf(name, SP_NAME, "%s", s ? b + 2 : "");
    if (!b) return card_absent(BOOT_GIF) ? 0 : '?';
    free(b);
    return s;
}

/* USB mode (navigation.c ringnav_usbmode, where the card's other jobs end): the job ends before
 * the card goes, its child killed and waited for, up to FF_GRACE_MS, its slot cleared, no toast. */
void startup_card_away(void) {
    if (!sp.pid) return;
    int pid = sp.pid, status;
    chapter_kill(pid, 9);
    stop_timer(&sp.timer);
    sp.pid = 0;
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
    char s = sp.slot;
    sp.pid = 0, sp.timer = 0; /* first: the toast's loop polls again */
    slot_clear(ok ? (s == 'a' ? 'b' : 'a') : s);
    /* The toast, under durations_poll's conditions: AWTK's nested loops quit newest first, so a
     * toast over a closing dialog would take its quit. A skipped toast is not queued. */
    if (!navigator_window_is_exist("updatemusic_dialog") &&
        !navigator_window_is_exist("usbmode_page") && usable() && !g_poweroff_state && !st.toasts &&
        !pointer_down())
        toast(ok ? tr("Startup animation saved") : tr("Could not save startup animation"));
    return 0;
}

/* Only a successful write, fsync and close may replace the active slot. */
static int startup_poll(const void *unused) {
    if (!sp.pid) return 0;
    int status = 0, got = waitpid(sp.pid, &status, 1); /* WNOHANG */
    unsigned ran = time_now_ms() - sp.at;
    if (!got || (got < 0 && *__errno_location() == 4)) { /* running, or EINTR */
        if (sp.killed && ran >= FF_GRACE_MS) return startup_end(0);
        if (!sp.killed && ran >= SP_WAIT_MS)
            chapter_kill(sp.pid, 9), sp.killed = 1, sp.at = time_now_ms();
        return 8; /* RET_REPEAT */
    }
    if (got != sp.pid || status || sp.killed) return startup_end(0);
    char mark[2 + SP_NAME];
    int n = tk_snprintf(mark, sizeof mark, "%c\n%s", sp.slot, sp.name);
    return startup_end(blob_io(BOOT_GIF, BOOT_GIF ".tmp", mark, (unsigned)n, 1));
}

static int startup_copy(const char *name, const unsigned char *data, unsigned n) {
    if (!data || !startup_fits(data, n))
        return toast(tr("Use a 376x320 H.264 MP4 with no sound, up to 1 MB, 5 s and 25 fps")), 0;
    char used = mark_slot(0);
    sp.slot = used == 'a' ? 'b' : 'a';
    if (used == '?' || !slot_clear(sp.slot))
        return toast(tr("Could not save startup animation")), 0;
    if (!card_room("/mnt/data", SP_ROOM_MB, 0))
        return toast(tr("Not enough room for the startup animation")), 0;
    char out[48];
    tk_snprintf(out, sizeof out, BOOT_GIF "-%c", sp.slot);
    mkdir(out, 0755);
    tk_snprintf(out, sizeof out, BOOT_GIF "-%c/" BOOT_CLIP_FILE, sp.slot);
    int pid = fork();
    if (!pid) {
        /* fork keeps the bytes we checked even if the card changes. Use only file descriptors
         * in the child, as another thread may have held a stdio lock at fork. */
        child_oom_first();
        int fd = open(out, 0x501, 0644); /* MIPS O_WRONLY | O_CREAT | O_EXCL */
        int ok = fd >= 0 && write(fd, data, n) == (int)n && !fsync(fd);
        if (fd >= 0 && close(fd)) ok = 0;
        child_exit(!ok);
    }
    if (pid < 0) return toast(tr("Could not save startup animation")), 0;
    sp.pid = pid, sp.killed = 0, sp.at = time_now_ms();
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
    if (sp.pid) return toast(tr("Preparing startup animation")), 0;
    /* Default: BOOT_GIF first, as a save names its slot last; the frames only once it's gone */
    if (k < 0) {
        if (!discard(BOOT_GIF)) return toast(tr("Could not save startup animation")), 0;
        slot_clear('a'), slot_clear('b');
    } else {
        char path[sizeof SP_DIR + SP_NAME];
        tk_snprintf(path, sizeof path, SP_DIR "/%s", sp.names[k]);
        unsigned n;
        unsigned char *data = read_all(path, SP_CLIP_MAX, &n);
        int ok = startup_copy(sp.names[k], data, n);
        free(data);
        if (!ok) return 0;
    }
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
    char mark = mark_slot(0);
    if (mark && mark != '?') return 1;
    int found = 0;
    void *d = opendir(SP_DIR);
    for (struct dirent *e; d && !found && (e = readdir(d));) found = listed(e->d_name);
    if (d) closedir(d);
    return found;
}

void startup_rows(widget_t *view) {
    char in_use[SP_NAME], mark = mark_slot(in_use);
    int on = mark != 0, k = 0;
    /* Clear an interrupted copy only when we know which slot the boot uses. */
    if (!sp.pid && mark != '?') {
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
