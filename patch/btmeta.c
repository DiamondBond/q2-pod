/* Bluetooth track information (docs/internals.md#bluetooth-track-information): the record q2mpris
 * (patch/mpris.c) sends to bluetoothd. The UI loop polls at most four times a second with
 * Bluetooth on, plus an immediate poll on link or privacy changes. It reads the same fields
 * as stock's send: the play status, g_play_id3_info's tags (the file's name for
 * an empty title), the queue place and the play time. A change, or a position away from the one
 * expected (a seek), writes the record whole. Between records q2mpris runs the clock on from the
 * record's CLOCK_MONOTONIC stamp.
 *
 * Hide Track Info, a row on the Bluetooth page for the device connected, gives it only "Q2 Pod", in
 * the record and in stock's own send. bluetoothd reads a track's text from the second. */
#include "navigation.h"

#define RECORD "/tmp/q2-bt/nowplaying" /* S90play makes the folder (tools/build.py BOOT_HOOK) */
#define ID3_GENRE 0x604
#define SEEK_S 3 /* a position this far from the one expected is a seek */
#define FIELD 200

static struct {
    unsigned key, at;    /* fnv of the last record without its position, 0 none; when it went */
    int sec, playing;    /* the position it gave, and whether it was playing */
    unsigned seek_track; /* np_track() at a seek, 0 none */
    int seek_to, seek_pending, seek_paused;
    char device[16]; /* the last device's hide_key, "" to read its setting again */
    int hide;        /* that device's Hide Track Info for the record */
} bm;

/* What stock's sendBtHeadsetPlayInfo hands libbtctl, which copies it to bluetoothd. A number under
 * 0 or a null text is left out of the receiver's answer. */
typedef struct {
    int track, tracks, length;
    const char *title, *artist, *album, *genre;
} bt_track;
static const bt_track hidden = { -1, -1, -1, "Q2 Pod", 0, 0, 0 };

/* Q2POD BTH and the connected device's address (as its volume's BTV), "" with none. */
static void hide_key(char *key) {
    headset_volume_key(key);
    if (*key) key[2] = 'H';
}
static int hide_on(const char *key) { return config_value("Q2POD", key, 2, 0); }

/* The link callback can run during a long idle or just after a poll. Refresh on the next UI
 * pass even when the usual 250 ms has not elapsed. */
static int refresh;
void btmeta_link_changed(void) {
    __atomic_store_n(&refresh, 1, __ATOMIC_RELEASE);
    loop_wake();
}

/* A track can start on another thread between two clicks, changing bluetoothd's answer
 * even when the UI sees the same setting at both polls. */
static int sent_hidden;
static void send_track(const bt_track *track, int hide) {
    btctl_notify_track_changed(hide ? &hidden : track);
    __atomic_store_n(&sent_hidden, hide, __ATOMIC_RELAXED);
}

/* sendBtHeadsetPlayInfo's one btctl_notify_track_changed, at each track's start, on whichever
 * thread started it. It reads the setting itself, as a track can start before the poll has seen a
 * new device. While a device is still connecting, the last one's answer holds. */
void ringnav_bt_track(const bt_track *track) {
    char key[16];
    hide_key(key);
    send_track(track, *key ? hide_on(key) : __atomic_load_n(&sent_hidden, __ATOMIC_RELAXED));
}

/* Another device, or the row's click: bluetoothd keeps the last track it was sent, so a change of
 * answer is sent on this pass. */
static void hide_sync(void) {
    char key[16];
    hide_key(key);
    if (!*key) return;
    int sent = __atomic_load_n(&sent_hidden, __ATOMIC_RELAXED);
    int hide = !strcmp(key, bm.device) ? bm.hide : hide_on(key);
    /* stock's send does nothing until the codec is known */
    if (sent && !hide && *(const volatile int *)bt_showcoding <= 0) return;
    memcpy(bm.device, key, sizeof key);
    bm.hide = hide;
    if (hide == sent) return;
    if (hide)
        send_track(&hidden, 1);
    else
        sendBtHeadsetPlayInfo(); /* nothing while stopped, as stock */
}

static void hide_text(void *label, int on) { list_toggle(label, tr("Hide Track Info"), on); }
static int hide_click(void *label, event_t *event) {
    char key[16];
    hide_key(key);
    if (!*key) return 0; /* gone since the row was built */
    int on = !hide_on(key);
    if (write_int_config(on, "Q2POD", key)) {
        toast(tr("Could not save setting"));
        return 0;
    }
    *bm.device = 0;
    __atomic_store_n(&refresh, 1, __ATOMIC_RELEASE);
    hide_text(label, on);
    return 0;
}
/* settings.c ringnav_btrows, with a device the Q2 plays to connected: 78 high, as stock's rows. */
void btmeta_row(widget_t *view) {
    char key[16];
    hide_key(key);
    if (!*key) return;
    widget_t *label = list_row(view, 0, 0, 0), *button = P(label, W_PARENT),
             *item = P(button, W_PARENT);
    hide_text(label, hide_on(key));
    widget_on(button, EVT_CLICK, hide_click, label);
    widget_resize(item, I(item, W_W), 78);
    widget_restack(item, 8);
}

/* Stock reports the old position until Play: a seek while paused gives its target until then, or
 * until another track. */
void btmeta_seek(int target) {
    bm.seek_track = np_track();
    bm.seek_paused = mclGetPlayStatus() == 3;
    bm.seek_to = target;
    bm.seek_pending = 1;
}

/* A tag as one line: control characters become spaces, and a cut falls on a UTF-8 character
 * boundary (a continuation byte is 10xxxxxx), so q2mpris never gets a torn character. */
static void bm_field(char *out, const char *in) {
    unsigned n = 0;
    for (; in[n] && n < FIELD - 1; n++) out[n] = (unsigned char)in[n] < 32 ? ' ' : in[n];
    if (in[n]) /* cut: back over any continuation bytes to the start of the torn character */
        while (n && ((unsigned char)in[n] & 0xc0) == 0x80) n--;
    out[n] = 0;
}

/* Each UI pass (playback_poll). */
void btmeta_poll(void) {
    static unsigned next;
    if (!(g_bluetoothflag || bt_linkstatus)) {
        bm.key = 0;
        bm.seek_pending = 0;
        return;
    }
    unsigned t = time_now_ms(), at, n;
    if (!__atomic_exchange_n(&refresh, 0, __ATOMIC_ACQUIRE) && (int)(t - next) < 0) return;
    next = t + 250;
    hide_sync();
    int status = mclGetPlayStatus(); /* 1 stopped, 2 playing, 3 paused */
    const char *id3 = (const char *)g_play_id3_info, *name = 0;
    void *r = queue_now(&at, &n);
    if (r) name = P(r, REC_NAME);
    char title[FIELD], artist[FIELD], album[FIELD], genre[FIELD];
    bm_field(title, id3[ID3_TITLE] || !name ? id3 + ID3_TITLE : name);
    bm_field(artist, id3 + ID3_ARTIST);
    bm_field(album, id3 + ID3_ALBUM);
    bm_field(genre, id3 + ID3_GENRE);
    int sec = 0, total = 0;
    if (player_playtime_and_length(&sec, &total) < 0 || status == 1) sec = total = 0;
    if (bm.seek_track && (status == 1 || np_track() != bm.seek_track)) {
        bm.seek_track = 0;
        bm.seek_pending = bm.seek_paused = 0;
    }
    if (status != 3) bm.seek_paused = 0;
    if (bm.seek_pending || bm.seek_paused) sec = bm.seek_to;
    unsigned place = playback_place(at) + 1;
    if (bm.hide) {
        memcpy(title, hidden.title, strlen(hidden.title) + 1);
        *artist = *album = *genre = 0;
        total = 0;
        place = 0;
    }
    char text[2048]; /* mpris.c RECORD_MAX: four fields and the numbers fit with room to spare */
    int k =
        tk_snprintf(text, sizeof text,
                    "status=%s\ntitle=%s\nartist=%s\nalbum=%s\ngenre=%s\nduration=%d\ntrack=%u\n",
                    status == 2   ? "Playing"
                    : status == 3 ? "Paused"
                                  : "Stopped",
                    title, artist, album, genre, total * 1000, place);
    unsigned key = fnv(FNV_SEED, (const unsigned char *)text);
    int expected = bm.sec + (bm.playing ? (int)((t - bm.at) / 1000) : 0);
    if (key == bm.key && sec <= expected + SEEK_S && sec + SEEK_S >= expected && !bm.seek_pending)
        return;
    tk_snprintf(text + k, sizeof text - (unsigned)k, "position=%d\nnow=%u\n", sec * 1000,
                (unsigned)now_ms());
    if (!blob_io(RECORD, RECORD ".tmp", text, strlen(text), 1)) return; /* again next pass */
    bm.key = key;
    bm.seek_pending = 0;
    bm.sec = sec;
    bm.at = t;
    bm.playing = status == 2;
}
