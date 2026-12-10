/* q2video, the sound helper (docs/internals.md#q2video): /usr/bin/q2video -s DEVICE VOLUME is
 * librespot's sink on Bluetooth or a USB DAC (spotify.c): stdin's 44.1 kHz sound on ALSA DEVICE
 * ("usb" for the USB DAC; VOLUME, Bluetooth's or a soft USB volume's 0-100, scales it as hciplayer
 * does there, and "h" before it marks an output that applies the volume itself), v and a byte the
 * volume set and q quit as datagrams on SINK_SOCK. No MIPS sysroot: the declarations below are
 * glibc 2.28's and alsa-lib's, with MIPS o32 constants. */
#define CHUNK 512                    /* frames per ALSA write, about 11 ms */
#define LATENCY 200000               /* ALSA buffer, us */
#define SINK_SOCK "/tmp/q2sink.sock" /* spotify.c SPOT_SINK */
#define SWAP_FILE "/tmp/q2swap"
#define MONO_FILE "/tmp/q2mono" /* peq.h's: an int, 1 for Mono Audio */
#define DAC "/dev/shanling_dac"
#define DAC_PCM 0xc0044d1bu  /* hciplayer sets it to 0 for each PCM track: undoes a DSD one */
#define DAC_MUTE 0xc0044d1fu /* hciplayer sets it on pause and close, clears it on start */

/* hciplayer's Bluetooth soft volume (its mixer_setvolume, 0x4287a4) for demo's volume v, 0-100,
 * in 1/65536: 0.002 v under 50, then 0.1 + 0.018 (v - 50), 1 at 100. */
int bt_gain(int v) {
    v = v < 0 ? 0 : v > 100 ? 100 : v;
    return 65536 * (v < 50 ? 2 * v : 18 * v - 800) / 1000;
}

/* n samples times gain g (at most 65536, so no sample overflows). */
void scale(short *s, unsigned n, int g) {
    for (unsigned i = 0; i < n; ++i) s[i] = (short)(s[i] * g >> 16);
}

/* Mono Audio: each of n stereo frames' channels their mean. */
void mono(short *s, unsigned n) {
    for (unsigned i = 0; i < 2 * n; i += 2) s[i] = s[i + 1] = (short)((s[i] + s[i + 1]) >> 1);
}

void swap(short *s, unsigned n) {
    for (unsigned i = 0; i < 2 * n; i += 2) {
        short left = s[i];
        s[i] = s[i + 1];
        s[i + 1] = left;
    }
}

#ifndef PEQ_HOST /* test/peq.py checks the above on the host */
int snprintf(char *, unsigned, const char *, ...);
void *memcpy(void *, const void *, unsigned);
char *strstr(const char *, const char *);
unsigned strlen(const char *);
struct pollfd {
    int fd;
    short events, revents;
};
struct sockaddr_un {
    unsigned short family;
    char path[108];
};
int open(const char *, int, ...), close(int), read(int, void *, unsigned),
    ioctl(int, unsigned, ...);
int poll(struct pollfd *, unsigned, int);
int socket(int, int, int), bind(int, const void *, unsigned), recv(int, void *, unsigned, int);
int atoi(const char *), unlink(const char *), usleep(unsigned), strcmp(const char *, const char *);
int setenv(const char *, const char *, int);
void *mmap(void *, unsigned, int, int, int, long);
int pthread_create(unsigned long *, const void *, void *(*)(void *), void *);
int snd_pcm_open(void **, const char *, int, int), snd_pcm_close(void *);
int snd_pcm_set_params(void *, int, int, unsigned, unsigned, int, unsigned);
int snd_pcm_recover(void *, int, int), snd_pcm_drain(void *);
const char *snd_strerror(int);
long snd_pcm_writei(void *, const void *, unsigned long);

#define O_RDWR 2
#define O_CLOEXEC 0x80000
#define AF_UNIX 1
#define SOCK_DGRAM 1 /* MIPS swaps it with SOCK_STREAM */

static struct {
    void *pcm;
    int gain;          /* bt_gain's, 65536 on the DAC */
    volatile int done; /* the sound ended */
    char error[64];    /* why sound_open found no device, or the writer stopped */
} au;

/* The flag file at path mapped, or 0 while it doesn't exist. */
static volatile int *flag_at(const char *path) {
    int fd = open(path, 0); /* O_RDONLY */
    if (fd < 0) return 0;
    void *p = mmap(0, sizeof(int), 1, 1, fd, 0); /* PROT_READ, MAP_SHARED */
    close(fd);
    return p != (void *)-1 ? p : 0;
}

static void *writer(void *unused) {
    short buf[2 * CHUNK];
    volatile int *mono_on =
        0; /* demo's MONO_FILE, looked for every hundredth chunk till it appears */
    volatile int *swap_on = 0;
    for (int end = 0, tries = 0; !end;) {
        if (!swap_on && !(tries % 100)) swap_on = flag_at(SWAP_FILE);
        if (!mono_on && !(tries % 100)) mono_on = flag_at(MONO_FILE);
        ++tries;
        unsigned got = 0;
        while (got < sizeof buf) {
            int r = read(0, (char *)buf + got, sizeof buf - got); /* stdin */
            if (r <= 0) {
                end = 1;
                break;
            } /* the short last block still plays */
            got += (unsigned)r;
        }
        unsigned frames = got / 4;
        if (!frames) break;
        if (au.gain < 65536) scale(buf, 2 * frames, au.gain);
        if (mono_on && *mono_on > 0) mono(buf, frames);
        if (swap_on && *swap_on > 0) swap(buf, frames);
        int recovered = 0;
        for (unsigned sent = 0; sent < frames;) {
            long r = snd_pcm_writei(au.pcm, buf + 2 * sent, frames - sent);
            if (r < 0) {
                int err = recovered ? (int)r : snd_pcm_recover(au.pcm, (int)r, 1);
                if (!err) {
                    recovered = 1;
                    continue;
                }
                /* a lost device ends the sink */
                return snprintf(au.error, sizeof au.error, "write: %s", snd_strerror(err)),
                       au.done = 1, (void *)0;
            }
            if (!r) {
                usleep(1000);
                continue;
            }
            sent += (unsigned)r;
            recovered = 0;
        }
    }
    return au.done = 1, (void *)0;
}

/* A datagram socket bound at path, a stale one unlinked first. */
static int dgram_listen(const char *path) {
    int sock = socket(AF_UNIX, SOCK_DGRAM | O_CLOEXEC, 0);
    struct sockaddr_un addr = { AF_UNIX, { 0 } };
    memcpy(addr.path, path, strlen(path) + 1);
    unlink(path);
    bind(sock, &addr, sizeof addr);
    return sock;
}

/* "usb", the USB DAC, as plughw:N,0: its card is the one /proc/asound/cards lists as "N [id]:
 * USB-Audio - name", 1 behind the headphone DAC's 0 (stock sets its volume on "hw:1"). */
static const char *usb_device(char *out) {
    char b[1024], *u;
    int fd = open("/proc/asound/cards", O_CLOEXEC), n = fd >= 0 ? read(fd, b, sizeof b - 1) : 0;
    if (fd >= 0) close(fd);
    b[n > 0 ? n : 0] = 0;
    if (!(u = strstr(b, ": USB-Audio - "))) return "plughw:1,0";
    while (u > b && u[-1] != '\n') --u;
    snprintf(out, 16, "plughw:%d,0", atoi(u));
    return out;
}

/* ALSA dev ("-" for none, "usb" for usb_device) into au.pcm at rate; Bluetooth or a USB DAC (a
 * volume, vol) get hciplayer's soft volume unless "h". The headphone DAC, plughw:0,0 (Spotify's
 * sink there with Mono Audio has an h volume), is readied: returns it, else -1; without a device,
 * au.error says which step failed and ALSA's reason. */
static int sound_open(const char *dev, const char *vol, unsigned rate) {
    int dac = -1, off = 0, err = 0, jack;
    char usb[16];
    if (!strcmp(dev, "usb")) dev = usb_device(usb);
    jack = !strcmp(dev, "plughw:0,0");
    au.gain = vol && vol[0] != 'h' ? bt_gain(atoi(vol)) : 65536;
    if (strcmp(dev, "-")) {
        /* hciplayer lets go of the device, muting the DAC, a moment after demo's stop; bluealsa
         * (one client a PCM) can take longer, so Bluetooth and USB get 5 s */
        for (int i = 0; i < (jack ? 20 : 50) && (err = snd_pcm_open(&au.pcm, dev, 0, 0)); ++i)
            au.pcm = 0, usleep(100000);
        if (err) snprintf(au.error, sizeof au.error, "open: %s", snd_strerror(err));
        /* bluealsa claims its PCM here, not at open: busy (-EBUSY) while hciplayer holds it */
        for (int i = 0;
             au.pcm && (err = snd_pcm_set_params(au.pcm, 2, 3, 2, rate, 1, LATENCY)) == -16 &&
             !jack && i < 50;
             ++i) /* S16_LE, RW_INTERLEAVED */
            usleep(100000);
        if (au.pcm && err)
            snd_pcm_close(au.pcm),
                au.pcm = 0, snprintf(au.error, sizeof au.error, "params: %s", snd_strerror(err));
        if (au.pcm && jack && (dac = open(DAC, O_RDWR | O_CLOEXEC)) >= 0)
            ioctl(dac, DAC_PCM, &off), ioctl(dac, DAC_MUTE, &off);
    }
    return dac;
}

/* A key from demo: v sets the soft gain, q quits. */
static void sink_key(int sock, int soft, int *quit) {
    char k[2] = { 0 };
    if (recv(sock, k, 2, 0) <= 0) return;
    if (k[0] == 'v') au.gain = soft ? bt_gain((unsigned char)k[1]) : 65536;
    *quit |= k[0] == 'q';
}

/* -s DEVICE VOLUME: librespot's sink off the headphone DAC (spotify.c, the card's aplay.sh): its
 * 44.1 kHz S16 stereo from stdin until it ends or the device fails, at the soft volume, with v and
 * q on SINK_SOCK. */
static int sink(char **argv) {
    int soft = argv[2][0] != 'h', quit = 0, sock = dgram_listen(SINK_SOCK);
    unsigned long thread = 0;
    sound_open(argv[1], argv[2], 44100);
    if (au.pcm && !pthread_create(&thread, 0, writer, 0))
        while (!au.done && !quit) {
            struct pollfd p = { sock, 1, 0 };
            if (poll(&p, 1, 500) > 0) sink_key(sock, soft, &quit);
        }
    /* an end, not a quit or a lost device: the buffer's last 200 ms still play (never paused in
     * ALSA, so the drain ends) */
    if (au.done && !quit && !au.error[0]) snd_pcm_drain(au.pcm);
    unlink(SINK_SOCK);
    return !au.pcm;
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    /* Stock ALSA's plug/prepare leaves a slave lock held; our PCM calls never overlap. */
    if (setenv("LIBASOUND_THREAD_SAFE", "0", 1)) return 1;
    for (int fd = 3; fd < 1024; ++fd) close(fd); /* demo's, inherited */
    if (argc > 3 && !strcmp(argv[1], "-s")) return sink(argv + 1);
    return 2;
}
#endif
