/* q2startup FILE: plays the Startup Screen's clip at power-on (tools/build.py LOGO_HOOK), silent,
 * on the monotonic clock. The clip is 376 (or 375) x 320 H.264 (startup_screen.c), so stock's
 * ffmpeg only decodes it, turns it clockwise as the splash is stored and cuts it to the panel:
 * nothing is scaled, and it reads no more than BOOT_SECS whatever the file says. Frames come on a
 * pipe; each is copied to the page not shown, which is then panned in, as demo does. A frame a
 * whole frame late is dropped. ffmpeg's own fbdev output is not used: on the build this came from,
 * it gave up on the Q2's panel. No MIPS sysroot: glibc 2.28's declarations, with MIPS o32
 * constants. */
#define FFMPEG "/usr/bin/ffmpeg"
#define BOOT_SECS "5" /* startup_screen.c CLIP_MS */
#define FPS 25
#define W 320 /* /dev/fb0: 320 x 375, 32 bpp, red at bit 16, two pages */
#define H 375

struct timespec {
    long sec, nsec;
};
int open(const char *, int, ...), close(int), read(int, void *, unsigned),
    ioctl(int, unsigned, ...);
int fork(void), execv(const char *, const char *const *), waitpid(int, int *, int), kill(int, int);
int dup2(int, int), pipe2(int *, int), fcntl(int, int, ...), usleep(unsigned),
    clock_gettime(int, struct timespec *);
void *mmap(void *, unsigned, int, int, int, long), *malloc(unsigned),
    *memcpy(void *, const void *, unsigned);
void _exit(int) __attribute__((noreturn)), (*signal(int, void (*)(int)))(int);

#define O_RDWR 2
#define O_CLOEXEC 0x80000
#define SIGKILL 9
#define SIGTERM 15
#define F_SETFD 2
#define FBIOGET_VSCREENINFO 0x4600
#define FBIOGET_FSCREENINFO 0x4602
#define FBIOPAN_DISPLAY 0x4606

static volatile int decoder; /* ffmpeg, which a SIGTERM (S90play's, past its wait) ends too */
static void stopped(int sig) {
    (void)sig;
    if (decoder > 0) kill(decoder, SIGKILL);
    _exit(1);
}

static long long now_ms(void) {
    struct timespec t;
    clock_gettime(1, &t); /* CLOCK_MONOTONIC */
    return t.sec * 1000LL + t.nsec / 1000000;
}

/* Frame n's fate at clock ms: 0 wait, 1 show, 2 drop (a whole frame late). */
static int frame_due(int n, long long clock) {
    long long due = (long long)n * 1000 / FPS;
    return clock < due ? 0 : clock < due + 1000 / FPS ? 1 : 2;
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    unsigned var[40], fix[17];
    int fb = open("/dev/fb0", O_RDWR | O_CLOEXEC), p[2];
    if (fb < 0 || ioctl(fb, FBIOGET_VSCREENINFO, var) || ioctl(fb, FBIOGET_FSCREENINFO, fix))
        return 1;
    unsigned line = fix[11], row = W * 4, size = row * H, y0 = var[5], back = y0 ? 0 : H;
    int one = var[3] < 2 * H; /* a single page: every frame goes on it, unpanned */
    if (one) back = 0;
    /* anything but the Q2's xres, yres, bpp and red offset: no drawing, so the first frame stays */
    if (var[0] != W || var[1] != H || var[3] < H || var[6] != 32 || var[8] != 16 || row > line ||
        (one ? 1 : 2) * H * line > fix[5])
        return 1;
    unsigned char *mem = mmap(0, fix[5], 3, 1, fb, 0), *frame = malloc(size);
    if (mem == (void *)-1 || !frame || pipe2(p, O_CLOEXEC)) return 1;
    signal(SIGTERM, stopped);
    int pid = fork();
    if (!pid) {
        const char *const args[] = { FFMPEG,
                                     "-nostdin",
                                     "-v",
                                     "quiet",
                                     "-t",
                                     BOOT_SECS,
                                     "-noautorotate",
                                     "-i",
                                     argv[1],
                                     "-map",
                                     "0:v:0",
                                     "-vf",
                                     "transpose=clock,format=bgra,crop=320:375:0:0",
                                     "-r",
                                     "25",
                                     "-f",
                                     "rawvideo",
                                     "pipe:3",
                                     0 };
        dup2(p[1], 3); /* onto itself keeps O_CLOEXEC, so it is cleared */
        fcntl(3, F_SETFD, 0);
        execv(FFMPEG, args);
        _exit(127);
    }
    decoder = pid;
    close(p[1]);
    long long start = 0; /* the first frame's: ffmpeg's own start is not the clip's time */
    int status, shown = 0;
    for (int n = 0; pid > 0; ++n) {
        unsigned have = 0;
        for (int r; have < size && (r = read(p[0], frame + have, size - have)) > 0;)
            have += (unsigned)r;
        if (have < size) break; /* the clip's end, or a clip ffmpeg can't play */
        if (!n) start = now_ms();
        long long clock = now_ms() - start, due = (long long)n * 1000 / FPS;
        if (clock < due) usleep((unsigned)(due - clock) * 1000), clock = due;
        if (frame_due(n, clock) == 2) continue;
        for (unsigned y = 0; y < H; ++y) memcpy(mem + (back + y) * line, frame + y * row, row);
        if (!one) {
            var[5] = back;
            ioctl(fb, FBIOPAN_DISPLAY, var);
            back = back ? 0 : H;
        }
        shown = 1;
    }
    if (pid > 0) kill(pid, SIGKILL), waitpid(pid, &status, 0);
    return !shown;
}
