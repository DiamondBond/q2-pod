/* A card app as Now Playing's source (docs/internals.md#now-playing-sources): one whose q2app holds
 * source=1 plays its own sound through q2video -s and says what plays in its status file, as
 * librespot does for Spotify. One source at a time, the last to start playing: while it plays it
 * holds standby, auto power-off and the DAC, and the media keys are its until local music, Spotify,
 * a station or a game with the sound takes the output. */
#include "navigation.h"

#define SRC_ALIVE_MS 10000          /* while it plays, its socket is checked this often */
#define SRC_SINK "/tmp/q2sink.sock" /* q2video -s's (video.c SINK_SOCK) */

/* The source as last read. slot: its app's slot + 1, 0 none; playing: its file says so; local:
 * something else took the output since it started, so it isn't the owner; gave: the slot + 1 of
 * one told to stop or found dead, which takes the source again only once its file has said
 * anything but playing. */
static struct {
    int slot, sock, playing, paused, local, gave;
    unsigned alive_at, duration, position, cover;
    unsigned long long at;
    char id[16], track[64], title[256], artist[256], album[256], codec[16], bitrate[16];
} src __attribute__((section(".scratch")));

static unsigned outs[APPS_MAX] __attribute__((section(".scratch"))); /* each .out's hash | 1 */

static void path_of(const char *id, const char *ext, char *out, unsigned n) {
    tk_snprintf(out, n, "/tmp/q2-%s%s", id, ext);
}

static void tell(const char *c) {
    char path[48];
    path_of(src.id, ".sock", path, sizeof path);
    dgram_send(&src.sock, path, c, 1); /* MSG_DONTWAIT: nobody reading never blocks */
}

/* Its socket takes a connection (nothing sent), as spotify.c's spot_alive: a crashed app leaves
 * its file saying playing. */
static int answers(const char *id) {
    struct unix_addr to = { 1, { 0 } };
    path_of(id, ".sock", to.path, sizeof to.path);
    int fd = socket(1, 1, 0), ok = fd < 0 || !connect(fd, &to, sizeof to); /* AF_UNIX, SOCK_DGRAM */
    if (fd >= 0) close(fd);
    return ok;
}

static void drop(void) {
    int sock = src.sock, gave = src.gave;
    memset(&src, 0, sizeof src);
    src.sock = sock, src.gave = gave;
}

/* The output for the app's q2video -s, written aside and renamed when it changes, whether it plays
 * or not: output_device's device and volume, the headphone DAC as plughw:0,0 with an h volume (the
 * DAC applies it). The source's running sink gets v and the volume, as Spotify's. */
static void output(int slot, const char *id) {
    char vol[5], out[24], path[48], tmp[52], v[2] = { 'v', (char)headset_gain() };
    const char *dev = output_device(vol);
    tk_snprintf(out, sizeof out, "%s %s%s\n", dev ? dev : "plughw:0,0", dev ? "" : "h", vol);
    unsigned h = fnv(FNV_SEED, (const unsigned char *)out) | 1;
    if (h == outs[slot]) return;
    path_of(id, ".out", path, sizeof path);
    path_of(id, ".out.tmp", tmp, sizeof tmp);
    void *f = fopen(tmp, "w");
    if (!f) return;
    fwrite(out, 1, strlen(out), f), fclose(f), rename(tmp, path);
    outs[slot] = h;
    if (src.slot == slot + 1 && source_status()) dgram_send(&src.sock, SRC_SINK, v, 2);
}

/* poll_one, every ADDON_POLL_MS, for each app with source=1: raw its status file as poll_one read
 * it, 0 while it isn't running (no pid file). One that starts playing, its socket answering, is
 * the source: the one before is told to stop, and the output is taken as spot_poll takes it. While
 * the source plays as the owner, standby, auto power-off and the DAC-off timer are held; the
 * screen's runs. ponytail: an app that never was the source, whose file says playing and whose
 * socket refuses (crashed, its loop still up), is probed every poll; once per SRC_ALIVE_MS would
 * need a mark per slot. */
void source_poll(int slot, const char *id, const char *raw) {
    int mine = src.slot == slot + 1, gave = src.gave == slot + 1;
    if (!raw) {
        outs[slot] = 0;
        if (gave) src.gave = 0;
        if (mine) drop();
        return;
    }
    output(slot, id);
    char state[12];
    field(raw, "state", state, sizeof state);
    int playing = !strcmp(state, "playing"), start = playing && (!mine || !src.playing);
    if (gave && !playing) src.gave = 0;
    if (gave && playing) return;
    if (!mine && !start) return;
    unsigned now = time_now_ms();
    if (playing && (start || now - src.alive_at >= SRC_ALIVE_MS)) {
        src.alive_at = now;
        if (!answers(id)) { /* its last word before a crash: no hold, no keys */
            if (mine) drop(), src.gave = slot + 1;
            return;
        }
    }
    if (!mine) {
        if (src.playing) tell("s"), src.gave = src.slot;
        drop();
        src.slot = slot + 1, src.alive_at = now;
        tk_snprintf(src.id, sizeof src.id, "%s", id);
    }
    field(raw, "track", src.track, sizeof src.track);
    field(raw, "title", src.title, sizeof src.title);
    field(raw, "artist", src.artist, sizeof src.artist);
    field(raw, "album", src.album, sizeof src.album);
    field(raw, "codec", src.codec, sizeof src.codec);
    field(raw, "bitrate", src.bitrate, sizeof src.bitrate);
    src.duration = (unsigned)number(raw, "duration");
    src.position = (unsigned)number(raw, "position");
    src.at = number(raw, "at");
    src.cover = (unsigned)number(raw, "cover");
    if (start) {
        src.local = 0;
        headset_manual();
        spot_yield();
        radio_stop();                               /* q2video -r holds the PCM */
        if (mclGetPlayStatus() != 1) player_stop(); /* 1 stopped; hciplayer holds it paused too */
        dac_take();
    }
    src.playing = playing;
    src.paused = !strcmp(state, "paused");
    if (playing && !src.local) {
        reset_poweroptions_timer(1, 1, 0); /* standby, auto power-off; not the screen's */
        if (I(g_dacoff_time, 0) > 0) I(g_dacoff_time, 0) = 0;
    } else if (!playing && mclGetPlayStatus() == 2)
        src.local = 1; /* local music plays: the keys are its again */
}

/* 2 playing, 3 paused, while the source owns the media keys; else 0. */
int source_status(void) {
    return src.slot && !src.local && (src.playing || src.paused) ? 3 - src.playing : 0;
}
unsigned source_session(void) { return fnv((unsigned)src.slot, (const unsigned char *)src.track); }
