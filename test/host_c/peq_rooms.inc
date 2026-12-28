/* The player's real filter, including negotiation and the loader.
 * Keep a read in flight across clicks and make the CPU budget deterministic. */
#include "peq.h"
#include <assert.h>
#include <errno.h>
#include <fenv.h>
#include <pthread.h>
#include <stdatomic.h>

char *peq_mpctx;
double peq_pts;
float peq_volume = 1;
int peq_next_flag, peq_length = 10, sought;
int peq_open(af_instance *af);
int hci_id(int number) { return 1; }

static _Thread_local int playing;
enum { AT_OPEN = 1, AT_CLEANUP };
static atomic_int hold, waiting, opens, live, fail;
static int slow, fail_start;
static long long timer(void) {
    static long long t;
    return t += slow ? 50000000 : 1;
}
static void pause_loader(int at) {
    if (hold == at && !waiting) {
        waiting = 1;
        while (hold) usleep(100);
        waiting = 0;
    }
}
static void wait_for_loader(void) {
    for (int i = 0; i < 1000 && !waiting; ++i) usleep(1000);
    assert(waiting);
}
static int checked_open(const char *path, int flags) {
    assert(!playing);
    ++opens;
    pause_loader(AT_OPEN);
    return open(path, flags);
}
static void *checked_calloc(size_t n, size_t size) {
    assert(!playing);
    if (atomic_exchange(&fail, 0)) return 0;
    void *p = calloc(n, size);
    assert(p);
    ++live;
    return p;
}
static void checked_free(void *p) {
    if (!p) pause_loader(AT_CLEANUP);
    if (p) --live;
    free(p);
}
#define now_ns timer
#define open checked_open
#define calloc checked_calloc
#define free checked_free
#include "surround.c"
#define pthread_create(...) (fail_start ? EAGAIN : pthread_create(__VA_ARGS__))
#include "room_loader.c"
#undef pthread_create
#undef free
#undef calloc
#undef open
#undef now_ns

static af_instance af;
static stereo_dsp *d;
static int rate;
static volatile int *feed, *mono, *fade;
static float pcm[4096 * 2];

static volatile int *flag(const char *path) {
    int fd = open(path, O_RDWR | O_CREAT | O_TRUNC, 0600);
    assert(fd >= 0 && !ftruncate(fd, 4));
    void *p = mmap(0, 4, PROT_WRITE | PROT_READ, MAP_SHARED, fd, 0);
    assert(p != MAP_FAILED && !close(fd));
    return p;
}
static int mode(int id) { return FEED_SURROUND | id << ROOM_SHIFT; }
static void track(int hz, int setting) {
    rate = hz;
    *feed = setting;
    af = (af_instance){0};
    af_data in = {0, 0, hz, 2, 0x1d, 4};
    assert(peq_open(&af) == 1 && af.control(&af, 0x10000100, &in) == 1);
    d = &((player_state *)af.setup)->stereo;
    peq_pts = 0;
}
static int play(int frames, float gain) {
    for (int i = 0; i < 2 * frames; ++i) pcm[i] = gain * ((i * 37 % 257) - 128) / 128;
    peq_pts += (double)frames / rate;
    af_data data = {pcm, 8 * frames, rate, 2, 0x1d, 4};
    playing = 1;
    assert(af.play(&af, &data) == &data);
    playing = 0;
    assert(data.audio == pcm && data.len % 8 == 0);
    for (int i = 0; i < data.len / 4; ++i) assert(fabsf(pcm[i]) <= 1);
    return data.len / 8;
}
static void quiet(void) {
    assert(play(1023, 0) == 1023);
    for (int i = 0; i < 2046; ++i) assert(pcm[i] == 0);
}
static void stop(void) {
    peq_next_flag = 1;
    af.uninit(&af);
    peq_next_flag = 0;
    for (int i = 0; i < 1000 && live; ++i) usleep(1000);
    assert(!live);
}
static void changing(int id) {
    *feed = mode(id);
    for (int i = 0; i < 1000 && !d->incoming; ++i) {
        assert(play(233, 1) == 233);
        if (d->request) usleep(100);
    }
    assert(d->incoming && d->incoming->key == room_key(rate, id) );
    assert(d->through_dry == !!(slow || d->room->spatial || d->incoming->spatial));
}
static void settled(int id) {
    for (int i = 0; i < 1000; ++i) {
        assert(play(509, 1) == 509);
        if (!d->incoming && !d->request && d->room && d->room->key == room_key(rate, id) &&
            d->room->wet == rate / 50) return;
        if (d->request) usleep(100);
    }
    assert(!"room did not settle");
}

/* Without a worker the room prepared at open still plays and closes.
 * The next track can start the worker and honour a live change. */
static void loader_start(void) {
    fail_start = 1;
    track(48000, mode(0));
    quiet();
    *feed = mode(1);
    assert(play(2048, .2f) == 2048 && d->room && d->room->key == room_key(rate, 0));
    assert(!d->incoming && d->request == room_key(rate, 1));
    stop();
    /* A failed DSE X load leaves control of width and attacks with the
     * playing path, whether dry or a previously prepared room. */
    for (int i = 0; i < 2; ++i) {
        track(48000, i ? mode(ROOM_X) : 0);
        quiet();
        struct surround *old = d->room;
        *feed = mode(ROOM_SPATIAL) | WIDTH_SMART | (18 << WIDTH_SHIFT) | (1 << DYNAMICS_SHIFT);
        assert(play(2048, .2f) == 2048 && d->room == old && !d->incoming);
        assert(d->request == room_key(rate, ROOM_SPATIAL));
        assert(d->history.smart.choice == 18 && d->history.dynamics.choice == 1);
        stop();
    }
    fail_start = 0;
    track(48000, mode(0));
    quiet();
    changing(1);
    settled(1);
    stop();
}

/* The control file can appear after format negotiation. A single byte
 * looks like DSE 1.0, but cannot select a room on its own. */
static void late_setting(void) {
    const char *saved = CROSSFEED_FILE ".saved";
    assert(!rename(CROSSFEED_FILE, saved));
    for (int short_file = 0; short_file < 2; ++short_file) {
        if (short_file) {
            int fd = open(CROSSFEED_FILE, O_WRONLY | O_CREAT, 0600);
            unsigned char level = FEED_SURROUND;
            assert(fd >= 0 && write(fd, &level, 1) == 1 && !close(fd));
        }
        track(48000, mode(1));
        assert(!d->room && !d->request);
        if (!short_file) stop();
    }
    assert(!rename(saved, CROSSFEED_FILE));
    settled(1);
    stop();
}

/* On a steady 1 kHz tone the unattenuated dry path is about 8 dB
 * louder than either room. Measure both ears in 5 ms windows. */
static void switch_level(int from, int to) {
    track(48000, mode(from));
    float before = 0, high = 0, low = 0;
    for (int i = -60; i < 1000; ++i) {
        for (int j = 0; j < 240; ++j)
            pcm[2*j] = pcm[2*j+1] = .25f * sinf(2 * M_PI * (j % 48) / 48);
        stereo_run(d, pcm, 240, mode(i < 0 ? from : to));
        float power = 0;
        for (int j = 0; j < 480; ++j) power += pcm[j] * pcm[j];
        if (i < 0) {
            before = power;
            continue;
        }
        if (power > high) high = power;
        if (!i || power < low) low = power;
        if (d->request) usleep(100);
        if (d->room->key != room_key(rate, to) || d->room->wet < rate/50) continue;
        assert(!d->hold && !d->dip);
        assert(high < 1.25f * fmaxf(before, power));
        assert(low > 0 && low < .5f * fminf(before, power));
        stop();
        return;
    }
    assert(!"room did not settle");
}

/* Turning Surround off while waiting for the new direct sound must
 * restore dry level over the next reads, without a step at either end. */
static void interrupt_switch(void) {
    track(48000, mode(ROOM_FIELD));
    quiet();
    changing(ROOM_STUDIO);
    assert(play(960, .1f) == 960 && d->hold && !d->incoming);
    for (int i = 0; i < 1920; ++i) pcm[i] = .5f;
    stereo_run(d, pcm, 17, 0);
    stereo_run(d, pcm + 34, 943, 0);
    assert(!d->room && !d->hold && !d->dip);
    assert(pcm[0] > 0 && pcm[0] < .1f && pcm[1919] == .5f);
    for (int i = 1; i < 1920; ++i)
        assert(pcm[i] >= pcm[i-1] && pcm[i] - pcm[i-1] < .002f);
    stop();
}

static void switches(int hz) {
    track(hz, mode(0));
    assert(d->room && d->room->key == room_key(hz, 0));
    quiet();
    for (int i = 1; i <= 2 * ROOM_COUNT; ++i) {
        slow = (i - 1) / ROOM_COUNT;
        changing(i % ROOM_COUNT);
        settled(i % ROOM_COUNT);
    }
    slow = 0;
    /* Crossfeed, Mono Audio and a route change let go of both banks. */
    changing(1);
    *feed = 2;
    for (int i = 0; i < 5; ++i) assert(play(2048, .1f) == 2048);
    assert(!d->room && !d->incoming && d->feed.on);
    *feed = mode(0);
    settled(0);
    *mono = 1;
    for (int i = 0; i < 5; ++i) assert(play(2048, .1f) == 2048);
    assert(!d->room && !d->feed.on && pcm[2046] == pcm[2047]);
    *mono = 0;
    settled(0);
    changing(1);
    sought = 1;
    quiet();
    sought = 0;
    assert(!d->incoming && d->room->key == room_key(hz, 1));
    changing(0);
    *feed = 0;
    for (int i = 0; i < 5; ++i) assert(play(2048, 0) == 2048);
    assert(!d->room && !d->incoming && !d->request);
    quiet();
    stop();
}

/* A seek cuts both tails. The listener may have reversed the switch or
 * turned Surround off since the incoming room started to play. */
static void seek_during_switch(int keep) {
    track(48000, mode(0));
    quiet();
    struct surround *old = d->room;
    changing(1);
    *feed = keep ? mode(0) : 0;
    sought = 1;
    quiet();
    sought = 0;
    assert(d->room == (keep ? old : NULL) && !d->incoming && !d->request && !d->through_dry);
    if (keep) settled(0);
    stop();
}

static void rapid(int next) {
    track(48000, mode(0));
    quiet();
    int before = opens;
    hold = AT_OPEN;
    *feed = mode(1);
    play(1024, .2f);
    wait_for_loader();
    for (int i = 0; i < 61 + next; ++i) {
        *feed = mode(i % 2);
        assert(play(128, .1f) == 128 && d->room->key == room_key(rate, 0));
    }
    hold = 0;
    settled(next);
    assert(opens == before + 1 + next);
    changing(1 - next);
    stop();
}

/* A new track can start before the old filter is uninitialized. Its request
 * must survive cancellation of the old filter's outstanding read. */
static void overlap(int hz) {
    track(48000, mode(0));
    quiet();
    hold = AT_OPEN;
    *feed = mode(1);
    play(1024, .1f);
    wait_for_loader();
    assert(d->request);
    af_instance old = af;
    track(hz, mode(0));
    quiet();
    *feed = mode(1);
    play(1024, .1f);
    assert(d->request);
    old.uninit(&old);
    hold = 0;
    settled(1);
    stop();
}

/* The old request finished, but its room is still waiting for the audio
 * thread. Keep the loader in cleanup while a different rate takes over. */
static void stale_room(void) {
    track(44100, mode(0));
    quiet();
    *feed = mode(1);
    assert(play(128, .1f) == 128 && d->request);
    for (int i = 0; i < 1000 && !__atomic_load_n(&ready, __ATOMIC_ACQUIRE); ++i) usleep(1000);
    assert(__atomic_load_n(&ready, __ATOMIC_ACQUIRE));
    hold = AT_CLEANUP;
    *feed = mode(0);
    assert(play(128, .1f) == 128 && !d->request);
    wait_for_loader();
    af_instance old = af;
    track(48000, 0);
    *feed = mode(1);
    assert(play(1024, .5f) == 1024 && pcm[0] == -.5f);
    assert(!d->room && !d->incoming && d->request == room_key(48000, 1));
    old.uninit(&old);
    hold = 0;
    settled(1);
    stop();
}

/* Corrupt one WAVE field at a time in the private copy. The samples and
 * their checksum are intact, so only the header can reject the file. */
static void bad_headers(int id) {
    int fd = open(files[id][1].path, O_RDWR);
    assert(fd >= 0);
    for (int offset = 0; offset < 56; offset += 4) {
        unsigned saved, bad = 0;
        assert(pread(fd, &saved, 4, offset) == 4);
        assert(pwrite(fd, &bad, 4, offset) == 4);
        assert(!room_prepare(room_key(48000, id)) && !live);
        assert(pwrite(fd, &saved, 4, offset) == 4);
    }
    /* A valid header with a non-finite or missing last tap must also
     * release the partly prepared room. */
    off_t last = lseek(fd, -4, SEEK_END);
    float saved, bad = NAN;
    assert(pread(fd, &saved, 4, last) == 4);
    assert(pwrite(fd, &bad, 4, last) == 4);
    assert(!room_prepare(room_key(48000, id)) && !live);
    assert(!ftruncate(fd, last));
    assert(!room_prepare(room_key(48000, id)) && !live);
    assert(pwrite(fd, &saved, 4, last) == 4);
    assert(!close(fd));
}

static void failures(void) {
    /* Lose the first allocation in both directions. No further click or new track. */
    for (int id = 0; id < ROOM_COUNT; ++id) {
        track(48000, mode(!id));
        quiet();
        int before = opens;
        fail = 1;
        *feed = mode(id);
        settled(id);
        assert(!fail && opens == before + 2 + 2 * (id == ROOM_SPATIAL) + (id == ROOM_FIELD || id == ROOM_STUDIO));
        stop();
    }
    track(48000, mode(0));
    quiet();
    struct surround *old = d->room;
    const char *file = files[1][1].path, *saved = PEQ_ROOT "/etc/backup";
    for (int i = 1; i < 4; ++i) {
        if (i == 1) assert(!rename(file, saved)); /* missing */
        if (i == 2) { /* truncated */
            int fd = open(file, O_CREAT | O_WRONLY, 0600);
            assert(fd >= 0 && write(fd, "RIFF", 4) == 4 && !close(fd));
        }
        if (i == 3) { /* correct length and format, wrong measurement */
            assert(!unlink(file) && !link(files[0][1].path, file));
        }
        int before = opens;
        *feed = mode(1);
        if (i == 2) {
            /* A new click while the worker still handles the cancellation
             * below. Both wake-ups see the same key. Only one may claim it. */
            assert(waiting && play(128, .1f) == 128);
            hold = 0;
        }
        for (int k = 0; k < 1000 && (k < 128 || opens < before + 2); ++k) {
            assert(play(1024, .1f) == 1024 && d->room == old && !d->incoming);
            usleep(500);
        }
        assert(opens == before + 2);
        if (i == 3) break;
        if (i == 1) hold = AT_CLEANUP;
        *feed = mode(0);
        settled(0);
        if (i == 1) wait_for_loader();
    }
    assert(!unlink(file) && !rename(saved, file));
    /* After a persistent error, the next gapless track gets a fresh attempt. */
    peq_pts = 9;
    play(1024, .1f);
    af.uninit(&af);
    track(48000, mode(1));
    assert(play(1024, 0) == 1024 && d->room == old && pcm[0] != 0);
    settled(1);
    stop();
}

/* Crossfeed and its limiter play on while the loader reads, then blend into the room. */
static void from_crossfeed(int hz) {
    track(hz, 3);
    for (int i = 0; i < 8; ++i) assert(play(4096, .5f) == 4096);
    assert(d->feed.to == 3 && !d->feed.ramp && !d->room);
    hold = AT_OPEN;
    *feed = mode(1);
    for (int i = 0; i < 32; ++i) {
        assert(play(1024, 1.4f) == 1024 && !d->room);
        assert(d->feed.to == 3 && d->feed.mix == 1 && d->feed.peak > 0);
    }
    wait_for_loader();
    hold = 0;
    for (int i = 0; i < 1000 && d->feed.on; ++i) {
        assert(play(509, 1.4f) == 509);
        if (d->request) usleep(100);
    }
    assert(d->room && !d->feed.on);
    settled(1);
    stop();
}

static int finish(const void *next) {
    af_data data = {pcm, 0, rate, 2, 9, 2};
    playing = 1;
    assert(peq_finish(&af, &data, sizeof pcm, next) == &data);
    playing = 0;
    assert(!data.len || (data.format == 0x1d && data.bps == 4 && !(data.len % 8)));
    return data.len / 8;
}

/* A last-frame impulse is still wholly inside the room at EOF. At every
 * rate its last block must match letting the same filter keep playing. */
static void endings(int hz, int id) {
    float reference[16384 * 2];
    for (int pass = 0; pass < 2; ++pass) {
        track(hz, mode(id));
        peq_pts = 9;
        pcm[0] = .75f, pcm[1] = 0;
        af_data data = {pcm, 8, hz, 2, 0x1d, 4};
        af.play(&af, &data);
        assert(!pcm[0] && !pcm[1]);
        int frames = id >= ROOM_SPATIAL ? 16384 : 4096;
        if (!pass) {
            for (int i = 0; i < frames; i += 4096) {
                assert(play(4096, 0) == 4096);
                memcpy(reference + 2*i, pcm, sizeof pcm);
            }
        } else {
            peq_next_flag = 1;
            assert(!finish(0));
            peq_next_flag = 0;
            int next[52] = {[0x3c/4] = 48000, [0x44/4] = 2};
            /* Force the spatial rooms to drain into their own buffer, even at 44.1 kHz. */
            int cap = id >= ROOM_SPATIAL ? 8 : (int)sizeof pcm;
            data.len = 0;
            assert(peq_finish(&af, &data, cap, hz == 48000 ? 0 : (const char *)next) == &data);
            int n = data.len / 8;
            assert(n > 0 && n < (id >= ROOM_SPATIAL ? hz / 25 : hz / 100));
            assert(n <= frames && !memcmp(data.audio, reference, 8 * n));
            for (int c = 0; c < 2; ++c) {
                int peak = 0;
                for (int i = 1; i < frames; ++i)
                    if (fabsf(reference[2*i+c]) > fabsf(reference[2*peak+c])) peak = i;
                assert(peak < n && reference[2*peak+c] != 0);
            }
            assert(!finish(0));
        }
        stop();
    }
}

/* Seek and replay with different controls. Muting the reflection bank
 * should expose the Field and Studio rooms, while X leaves Zenith shut on these inputs. */
static void spatial_routing(int hz, int id) {
    int width = WIDTH_SMART | (18 << WIDTH_SHIFT), low = 1 << DYNAMICS_SHIFT;
    int base = mode(id);
    track(hz, base);
    float reference[4][4096 * 2];
    for (int pass = 0; pass < 5; ++pass) {
        int flags[] = {low, low | width, 0, low, low};
        *feed = base | flags[pass];
        sought = pass != 0;
        if (pass == 4) {
            spatial *x = d->room->spatial;
            memset(x->early.h, 0, x->early.count * SHORT_BINS * sizeof(response));
            memset(x->room.h, 0, x->room.count * BINS * sizeof(response));
        }
        unsigned seed = 74;
        double delta[2] = {0};
        for (int block = 0; block < 4; ++block) {
            for (int i = 0; i < 8192; ++i) {
                seed = 1664525u * seed + 1013904223u;
                pcm[i] = block < 2 && (i & 1) ? pcm[i-1] : (int)seed * 0x1p-34f;
            }
            af_data data = {pcm, sizeof pcm, hz, 2, 0x1d, 4};
            assert(af.play(&af, &data) == &data && data.len == sizeof pcm);
            sought = 0;
            if (!pass) memcpy(reference[block], pcm, sizeof pcm);
            for (int i = 0; i < 8192; ++i) {
                double diff = pcm[i] - reference[block][i];
                delta[block / 2] += diff * diff;
            }
        }
        if (pass == 1) assert(delta[0] < 1e-10 && delta[1] > 1e-4);
        if (pass == 4) {
            if (id != ROOM_SPATIAL) assert(delta[0] > 1e-3 && delta[1] > 1e-3);
            else assert(!delta[0] && !delta[1]);
        }
        if (pass == 2) assert(delta[0] > 1e-4); /* Dynamics changed the attack */
        if (pass == 3) assert(!delta[0] && !delta[1]); /* seek resets both histories */
    }
    stop();
}

/* The unbounded shelf cascade would overflow a float before the room
 * or Dynamics could measure it. play() checks every output sample. */
static void stacked_shelves(void) {
    peq_preset p;
    peq_default(&p);
    p.bypass = 0;
    p.automatic = 1;
    p.count = 20;
    for (int i = 0; i < p.count; ++i) p.bands[i] = (peq_band){1, 1, 1000, 24, 10};
    assert(peq_save(PEQ_ACTIVE, &p, 1) == 1);
    for (int id = 0; id < ROOM_COUNT; ++id) {
        track(48000, mode(id) | (1 << DYNAMICS_SHIFT));
        feclearexcept(FE_INVALID | FE_OVERFLOW);
        for (int i = 0; i < 5; ++i) assert(play(4096, .5f) == 4096);
        assert(!fetestexcept(FE_INVALID | FE_OVERFLOW));
        stop();
    }
    assert(!unlink(PEQ_ACTIVE));
}

/* Mute Zenith and then the side speakers in turn. Both must come through
 * on sparse stereo, disappear on a crash and recover after the hold. */
static void spatial_protection(int hz) {
    struct surround *s = room_prepare(room_key(hz, ROOM_SPATIAL));
    assert(s);
    spatial *x = s->spatial;
    x->width = .15f;
    x->dynamics = .20f;
    enum { HIT = 84, PARTS_TO_PLAY = 180 };
    double energy[2][3] = {{0}};
    float input[2 * EARLY], out[2 * EARLY], reference[PARTS_TO_PLAY][2 * EARLY];
    for (int pass = 0; pass < 3; ++pass) {
        reset_room(s, hz, 0);
        if (pass == 1) {
            memset(x->early.h, 0, x->early.count * SHORT_BINS * sizeof(response));
            memset(x->room.h, 0, x->room.count * BINS * sizeof(response));
        }
        if (pass == 2) memset(x->lateral.h, 0, x->lateral.count * SHORT_BINS * sizeof(response));
        unsigned seed = 114;
        float noise[2] = {0};
        for (int k = 0; k < PARTS_TO_PLAY; ++k) {
            for (int i = 0; i < EARLY; ++i) {
                float centre = .20f * sinf(2 * 3.14159265f * (k * EARLY + i) / 104);
                for (int ch = 0; ch < 2; ++ch) {
                    seed = 1664525u * seed + 1013904223u;
                    float v = (int)seed * 0x1p-31f;
                    noise[ch] = .88f * noise[ch] + .12f * v;
                    input[2*i+ch] = centre + .24f * noise[ch] + (k == HIT ? .79f * v : 0);
                }
            }
            room(s, input, out, EARLY);
            if (k == HIT + 3) assert(x->stream.scene.hold > 0 && !x->stream.scene.return_gain);
            int interval = k < HIT && k > 48 ? 0 : k >= HIT + 3 && k <= HIT + 6 ? 1 :
                           k >= PARTS_TO_PLAY - 30 ? 2 : -1;
            for (int i = 0; i < 2 * EARLY; ++i) {
                if (pass && interval >= 0) {
                    double d = out[i] - reference[k][i];
                    energy[pass-1][interval] += d*d;
                }
                reference[k][i] = out[i];
            }
        }
    }
    for (int i = 0; i < 2; ++i) {
        assert(energy[i][0] > 1e-5 && !energy[i][1] && energy[i][2] > 1e-5);
    }
    checked_free(s);
}

/* Measure the new attack and a held tone separately in the same output.
 * The two lower tones start together to trigger the shared detector. */
static void spatial_dynamics(int hz, int id) {
    const double step = 2 * 3.141592653589793 / 512;
    double power[2][2];
    for (int low = 0; low <= 1; ++low) {
        int flags = mode(id) | WIDTH_SMART | (18 << WIDTH_SHIFT) | (low << DYNAMICS_SHIFT);
        track(hz, flags);
        for (int block = 0; block < 2; ++block) {
            for (int i = 0; i < 4096; ++i) {
                double t = step * (i % 512);
                float v = .05 * sin(32 * t);
                if (block && i >= 2048) v += .16 * sin(t) + .10 * sin(4 * t);
                pcm[2*i] = pcm[2*i+1] = v;
            }
            stereo_run(d, pcm, 4096, flags);
        }
        unsigned start = 2048 + arrival(d->room, hz) + PEAK_DELAY;
        assert(start + 512 <= 4096);
        for (int held = 0; held <= 1; ++held) {
            double re = 0, im = 0;
            for (int i = 0; i < 512; ++i) {
                double t = step * i;
                double v = pcm[2*(start+i)] * (1 - cos(t));
                re += v * cos((held ? 32 : 4) * t);
                im += v * sin((held ? 32 : 4) * t);
            }
            power[low][held] = re*re + im*im;
        }
        stop();
    }
    assert(power[0][0] > 0 && power[1][0] > 1.12 * power[0][0]);
    assert(fabs(power[1][1] - power[0][1]) < .02 * power[0][1]);
}

/* Let one or both channels go silent while the coherence estimates decay. */
static void spatial_tail(int hz, int id) {
    struct surround *s = room_prepare(room_key(hz, id));
    assert(s);
    s->spatial->width = .15f;
    s->spatial->dynamics = .2f;
    float *in = s->spatial->stream.signal + 2 * DIRECT;
    /* A fading channel still has nonzero samples before digital silence. */
    for (int i = 0; i < WINDOW; ++i) {
        float wave = sinf(.05f * i);
        in[2*i] = .1f * wave;
        in[2*i+1] = 1e-20f * wave;
    }
    feclearexcept(FE_UNDERFLOW);
    assert(delayed_copy(s->spatial, in) == 0);
    assert(!fetestexcept(FE_UNDERFLOW));
    memset(s->sum, 0, SHORT_BINS * sizeof(pair));
    s->sum[1].l.re[0] = 1e-20f;
    s->sum[1].r.im[0] = -1e-20f;
    spatial_power(s->spatial, s->sum);
    assert(!fetestexcept(FE_UNDERFLOW));
    spatial_hop(s, 0, 0);
    assert(!fetestexcept(FE_UNDERFLOW));
    for (int keep = 0; keep <= 1; ++keep) {
        for (int i = 0; i < WINDOW; ++i)
            in[2*i] = in[2*i+1] = .1f * sinf(2 * 3.14159265f * i / 48);
        for (int i = 0; i < 20; ++i) spatial_hop(s, 0, 0);
        for (int i = 0; i < WINDOW; ++i) {
            if (!keep) in[2*i] = 0;
            in[2*i+1] = 0;
        }
        feclearexcept(FE_UNDERFLOW);
        for (int i = 0; i < 320; ++i) spatial_hop(s, 0, 0);
        assert(!fetestexcept(FE_UNDERFLOW));
    }
    checked_free(s);
}

/* The long wet bank has its own partial sums, even without extra speakers.
 * Neither the last loader FFT nor the old upper bins can reach silence. */
static void room_silence(int hz, int id) {
    track(hz, mode(id) | WIDTH_SMART | (18 << WIDTH_SHIFT) | (1 << DYNAMICS_SHIFT));
    int blocks = 3 * hz / room_rate(hz);
    for (int pass = 0; pass < 2; ++pass) {
        if (pass) {
            for (int i = 0; i < blocks; ++i) play(4096, .1f);
            sought = 1;
        }
        for (int i = 0; i < blocks; ++i) {
            assert(play(4096, 0) == 4096);
            sought = 0;
            for (int j = 0; j < 8192; ++j) assert(!pcm[j]);
        }
    }
    stop();
}

static void joins(void) {
    track(48000, mode(1));
    peq_pts = 9;
    play(2041, .1f);
    struct surround *a = d->room;
    assert(a->detector.at == 2041 % BATCH);
    /* A FLAC preload has only STREAMINFO, an MP3 has its count in wf. */
    unsigned char info[34] = {[10] = 0x0b, [11] = 0xb8, [12] = 2};
    int next[52] = {[2] = 0x43614c66, [0xc8/4] = (int)info, [0xcc/4] = sizeof info};
    assert(!finish(next));
    af.uninit(&af);
    track(48000, mode(1));
    assert(play(2048, 0) == 2048 && d->room == a && pcm[0] != 0); /* gapless tail */
    assert(a->detector.at == (2041 + 2048) % BATCH);
    peq_pts = 9;
    play(2048, 5);
    assert(d->feed.peak > 0);
    sought = 1;
    quiet(); /* discard the lookahead and the held gain together */
    sought = 0;
    assert(a->detector.at == 1023 % BATCH && !d->feed.peak);
    play(2048, .1f);
    unsigned short wf[] = {0x55, 2, 48000, 0};
    next[2] = 0x55, next[0x3c/4] = 48000, next[0xc4/4] = (int)wf;
    assert(!finish(next));
    next[2] = wf[0] = 0x161, next[0x3c/4] = 0; /* WMA has both fields in wf */
    assert(!finish(next));
    wf[1] = 1;
    assert(finish(next) > 0);
    af.uninit(&af);
    track(44100, mode(1));
    quiet(); /* different rate */
    stop();

    /* Raw AAC has no sh_audio format yet. The 22.05 kHz core in HE-AAC
     * can decode at 44.1, so it cannot establish a same-rate join. */
    unsigned char h[] = {0xff, 0xf1, 0x50, 0x80, 1, 0x1f, 0xfc, 0};
    int packet[11] = {sizeof h, [0x28/4] = (int)h};
    int ds[19] = {[0x48/4] = (int)packet};
    int raw[52] = {(int)ds, 0, 0x4134504d};
    track(44100, mode(1));
    play(1024, .1f);
    assert(!finish(raw));
    h[2] = 0x5c;
    assert(finish(raw) > 0);
    stop();

    *fade = 1000;
    track(48000, mode(1));
    peq_pts = 6;
    int held = 0;
    for (int i = 0; i < 187; ++i) held += 1024 - play(1024, .4f);
    assert(held > 0);
    wf[1] = 2;
    assert(finish(next) > 0); /* the delayed frames join this track's own fade */
    af.uninit(&af);
    *fade = 0;
    track(48000, mode(1));
    assert(play(1024, 0) == 1024 && pcm[0] != 0); /* the held tail is mixed once */
    changing(0);
    settled(0);
    for (int i = 0; i < 90; ++i) assert(play(1024, 0) == 1024);
    quiet();
    stop();
}

/* A lead with vibrato settles on a note longer than the gap hold. After
 * a 200 ms pause only the same steady note can renew the hold. */
static void width_changes(int after) {
    int flags = mode(ROOM_X) | (18 << WIDTH_SHIFT) | WIDTH_SMART | (1 << DYNAMICS_SHIFT);
    track(48000, flags);
    for (int i = 0; i < 400; ++i) {
        for (int j = 0; j < 240; ++j) {
            float t = 2 * 3.14159265f * (240 * i + j) / 48000;
            float p = (i < 260 ? 180 : after) * t + (i < 100 ? .55f * sinf(5 * t) : 0);
            float mid = .052f * cosf(4 * p) + .043f * sinf(6 * p) + .025f * sinf(10 * p);
            if (i >= 220 && (i < 260 || !after)) mid = 0;
            float side = .012f * sinf(2000 * t);
            pcm[2*j] = mid + side;
            pcm[2*j+1] = mid - side;
        }
        stereo_run(d, pcm, 240, flags);
        float trim = d->history.focus.trim.mix;
        if (i < 12) assert(trim == 0);
        if (i == 30) assert(trim > .2f && trim < .4f);
        if (i >= 100 && i < 285) assert(trim > .49f && trim <= .5f);
        if (i == 399) assert(after == 180 ? trim > .49f : trim > .08f && trim < .14f);
    }
    if (after == 180) {
        /* Reverse the switch to plain width before the lead has faded. */
        memset(pcm, 0, sizeof pcm);
        stereo_run(d, pcm, 240, flags & ~WIDTH_SMART);
        assert(d->history.focus.trim.left && !d->history.focus.trim.choice);
        width_focus *lead = &d->history.focus;
        assert(!lead->low.to && !lead->voice.to && !lead->high.to);
        stereo_run(d, pcm, 240, flags);
        assert(d->history.focus.hold && d->history.focus.trim.choice);
    } else if (!after) {
        /* Change Smart Width both ways during the slide out of DSE Pro. */
        int wide = flags & ~mode(ROOM_X);
        width_focus *lead = &d->history.focus;
        memset(pcm, 0, sizeof pcm);
        stereo_run(d, pcm, 240, wide & ~WIDTH_SMART);
        stereo_run(d, pcm, 240, wide);
        assert(lead->left && lead->low.to == 1 && lead->voice.to == 1 && lead->high.to == 1);
        stereo_run(d, pcm, 240, wide & ~WIDTH_SMART);
        assert(lead->left && !lead->low.to && !lead->voice.to && !lead->high.to);
    }
    sought = 1;
    quiet();
    sought = 0;
    assert(!d->history.focus.trim.mix && !d->history.focus.hold && !d->history.focus.period);
    stop();
}

/* The FFTs of the adjustable partitions survive a seek. Nothing from
 * the preceding recording should survive in their first output. */
static void room_reset(int hz) {
    track(hz, mode(ROOM_X) | (18 << WIDTH_SHIFT) | WIDTH_SMART);
    float first[4][4096 * 2];
    for (int i = 0; i < 4; ++i) {
        assert(play(4096, .1f) == 4096);
        memcpy(first[i], pcm, sizeof pcm);
    }
    struct surround *s = d->room;
    s->air.evidence = 1;
    s->air.lift = .18f;
    for (int i = 0; i < 5; ++i) assert(play(4096, .1f) == 4096);
    assert(s->applied[0] > 0 && s->lifted[0] > 0);
    sought = 1;
    for (int i = 0; i < 4; ++i) {
        assert(play(4096, .1f) == 4096);
        sought = 0;
        assert(!memcmp(first[i], pcm, sizeof pcm));
    }
    assert(d->room == s && !s->air.cut && !s->applied[0]);
    assert(!s->air.lift && !s->lifted[0]);
    stop();
}

/* At one quarter the sample rate the peak is the hypotenuse of two
 * successive samples. Phase the left speaker so both samples fall below
 * the ceiling at the near ear, with an overload between them. */
static void intersample(int id) {
    int setting = mode(id);
    track(48000, setting);
    float wave[4] = {.125f, 0, -.125f, 0};
    for (int pass = 0; pass < 3; ++pass) {
        d->cut = pass == 1 ? .5f : 0; /* following volume gives enough headroom on pass 1 */
        for (int block = 0; block < 12; ++block) {
            for (int i = 0; i < 4096; ++i) {
                pcm[2*i] = wave[i%4];
                pcm[2*i+1] = 0;
            }
            stereo_run(d, pcm, 4096, setting);
        }
        float a = pcm[0], b = pcm[2];
        if (pass == 0) {
            float scale = .75f * wave[0] / (a*a + b*b);
            wave[0] = (a+b)*scale;
            wave[1] = (a-b)*scale;
            wave[2] = -wave[0];
            wave[3] = -wave[1];
        } else if (pass == 1)
            assert(fabsf(a-.75f) < 1e-5f && fabsf(b-.75f) < 1e-5f);
        else {
            float peak = hypotf(a, b);
            assert(peak > .88f && peak <= x_ceiling);
        }
    }
    stop();
}

/* Recompute the bound over the entire queue, including both sides of
 * every batch boundary. The player keeps only the new part of each scan. */
static int quiet_queue(const float *x) {
    for (int ear = 0; ear < 2; ++ear) {
        float peak = 0, curve = 0;
        for (int i = 2 + ear; i < 2 * (PEAK_DELAY + BATCH - 1); i += 2) {
            float v = fabsf(x[i]), bend = fabsf(2*x[i] - x[i-2] - x[i+2]);
            if (v > peak) peak = v;
            if (bend > curve) curve = bend;
        }
        if (peak + .85f*curve >= .89f) return 0;
    }
    return 1;
}

/* Compare the settled path with one call per frame through quiet passages,
 * a held overload, release and software volume changes. */
static void limiter_batches(int hz) {
    struct surround *s = room_prepare(room_key(hz, ROOM_X));
    assert(s);
    reset_room(s, hz, 0);
    true_peak one = s->detector;
    xfeed_dsp slow_feed = {0}, fast_feed = {0};
    xfeed_reset(&slow_feed, hz);
    fast_feed = slow_feed;
    float single[2*BATCH], batch[2*BATCH];
    for (int j = 0; j < 1024; ++j) {
        stereo_output out = {.cut = j >= 400 && j < 550 ? .5f : 0};
        int quiet = quiet_queue(one.audio);
        for (int i = 0; i < 2*BATCH; ++i) {
            int k = 2*BATCH*j+i;
            float level = j >= 96 && j < 390 ? 1.5f : .125f;
            if (j < 96 && i == j % (2*BATCH) && j % 7 == 0) level = 2;
            s->samples[i] = level * ((37*k % 257) - 128) / 128;
            single[i] = s->samples[i];
            if (s->factor > 1) {
                s->high->dry[i] = (i%5-2) * .015625f;
                single[i] += s->high->dry[i];
            }
        }
        for (int i = 0; i < 2*BATCH; i += 2) {
            float preview = anticipate(&one, single+i, hz/50, hz/50);
            stereo_limit(&slow_feed, &out, single+i, 0, 0, 0, x_ceiling, preview);
        }
        limit_batch(s, &fast_feed, &out, batch, 0, hz/50);
        assert(s->detector.cold == quiet);
        assert(fast_feed.peak == slow_feed.peak);
        assert(!memcmp(single, batch, sizeof single));
    }
    checked_free(s);
}

/* The same attack detector and delay must work with Smart Width on or off.
 * A bass onset is unchanged, a sharp hit gets lift, and turning Dynamics
 * off clears the hold even when the ramp ends in the middle of a read. */
static void attack(int width) {
    float plain[4096 * 2];
    for (int high = 0; high <= 1; ++high) {
        int setting = mode(ROOM_X) | width | (high * 2 << DYNAMICS_SHIFT);
        track(48000, setting);
        for (int i = 0; i < 4096; ++i) {
            pcm[2*i] = .3f * sinf(.5f + 2 * 3.14159265f * 20 * i / rate);
            pcm[2*i+1] = .4f * pcm[2*i];
        }
        stereo_run(d, pcm, 4096, setting);
        if (!high) memcpy(plain, pcm, sizeof plain);
        else assert(!memcmp(plain, pcm, sizeof plain));
        assert(!d->room->guard.hold);
        stop();
    }
    int setting = mode(ROOM_X) | width;
    track(48000, setting | (2 << DYNAMICS_SHIFT));
    memset(pcm, 0, sizeof pcm);
    pcm[0] = pcm[1] = .3f;
    stereo_run(d, pcm, 256, *feed);
    assert(d->room->guard.hold && d->room->guard.high);
    memset(pcm, 0, sizeof pcm);
    stereo_run(d, pcm, 1024, mode(ROOM_X));
    assert(!d->room->guard.hold && !d->room->guard.high && !d->history.hit);
    /* A bad final frame can reach both paths during the slide to dry. */
    pcm[0] = NAN;
    pcm[1] = INFINITY;
    stereo_run(d, pcm, 1, 0);
    assert(isfinite(pcm[0]) && isfinite(pcm[1]));
    stop();
}

/* Reverse a slide twice. The very first dry sample must come from the
 * current input, even when the read continues past the end of the slide. */
static void reverse_delay(int hz, int extra) {
    track(hz, mode(ROOM_X));
    quiet();
    *feed = 0;
    assert(play(hz/100, 0) == hz/100);
    *feed = mode(ROOM_X);
    assert(play(hz/400, 0) == hz/400);
    *feed = 0;
    int left = hz/50 - hz/100 + hz/400;
    while (left > 509) {
        assert(play(509, 0) == 509);
        left -= 509;
    }
    memset(pcm, 0, sizeof pcm);
    float *dry = pcm + 2*(left-1);
    dry[0] = .25f;
    dry[1] = -.125f;
    stereo_run(d, pcm, left + extra, 0);
    assert(!d->room && dry[0] == .25f && dry[1] == -.125f);
    for (int i = 2; i < 2*(extra+1); ++i) assert(!dry[i]);
    stop();
}

/* The incoming room takes over before a new choice can play.
 * Follow the actual handover in both directions, including via dry. */
static void reverse_room(int from, int via_dry) {
    track(48000, mode(from));
    quiet();
    slow = via_dry;
    changing(1 - from);
    *feed = mode(from);
    assert(play(377, 0) == 377 && d->incoming);
    struct surround *x = from == ROOM_X ? d->room : d->incoming;
    int n = via_dry ? d->room->wet : rate/50 - d->incoming->wet;
    int wet = from == ROOM_X ? n : via_dry ? 0 : rate/50 - n;
    assert(fabsf(x->guard.mix - (float)wet / (rate/50)) < 1e-6f);
    assert(play(n + 17, 0) == n + 17 && !d->incoming);
    if (from == ROOM_CLASSIC) {
        float mix = via_dry ? 17.0f / (rate/50) : 1;
        assert(fabsf(d->room->guard.mix - mix) < 1e-6f);
    }
    slow = 0;
    stop();
}

/* A block at another rate passes through. No pre-gap samples may sound
 * when the negotiated rate returns, even without Smart Width or Dynamics. */
static void format_gap(void) {
    for (int id = -1; id < ROOM_COUNT; ++id) {
        track(44100, id < 0 ? 2 : mode(id));
        for (int i = 0; i < 4; ++i) play(4096, .5f);
        if (id == ROOM_X) {
            *fade = 1000;
            peq_pts = 9;
            assert(play(4096, .5f) < 4096);
        }
        af_data gap = {pcm, 0, 48000, 2, 0x1d, 4};
        assert(af.play(&af, &gap) == &gap && d->started);
        gap.len = 128 * 8;
        assert(af.play(&af, &gap) == &gap && !d->started);
        *fade = 0;
        for (int i = 0; i < 4; ++i) quiet();
        stop();
    }
}

static void effects(void) {
    peq_preset p;
    peq_default(&p);
    p.bypass = 0;
    p.automatic = 2;
    p.preamp = -6;
    p.bands[0] = (peq_band){1, 0, 1000, 3, 1};
    assert(peq_save(PEQ_ACTIVE, &p, 1) == 1);
    int flags = (10 << WIDTH_SHIFT) | WIDTH_SMART | (2 << DYNAMICS_SHIFT);
    track(44100, mode(0) | flags);
    for (int id = 1; id <= ROOM_COUNT; ++id) {
        *feed = mode(id % ROOM_COUNT) | flags;
        settled(id % ROOM_COUNT);
        assert(!((player_state *)af.setup)->dsp.current.bypass);
        assert(!d->feed.on);
        if (id % ROOM_COUNT >= ROOM_SPATIAL) {
            assert(fabsf(d->room->spatial->width - .4f) < .0001f && fabsf(d->room->spatial->dynamics - .4f) < .0001f);
            assert(!d->history.smart.choice && !d->history.dynamics.choice);
        } else
            assert(d->history.smart.choice == 10 && d->history.dynamics.choice == 2);
        assert(play(4096, 5) == 4096); /* linked overload protection */
        assert(!!d->history.focus.trim.choice == (id % ROOM_COUNT == ROOM_X));
        if (id % ROOM_COUNT)
            for (int i = 0; i < 8192; ++i) assert(fabsf(pcm[i]) <= x_ceiling);
    }
    stop();
    assert(!unlink(PEQ_ACTIVE));
}

int main(void) {
    feed = flag(CROSSFEED_FILE);
    mono = flag(MONO_FILE);
    fade = flag(XFADE_FILE);
    bad_headers(ROOM_X);
    bad_headers(ROOM_FIELD); /* fail after loading the front */
    bad_headers(ROOM_STUDIO);
    loader_start();
    late_setting();
    switch_level(ROOM_FIELD, ROOM_STUDIO);
    switch_level(ROOM_STUDIO, ROOM_FIELD);
    interrupt_switch();
    format_gap();
    int rates[] = {44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000};
    for (unsigned i = 0; i < sizeof rates / sizeof *rates; ++i) switches(rates[i]);
    seek_during_switch(0);
    seek_during_switch(1);
    rapid(0);
    rapid(1);
    overlap(44100);
    overlap(48000);
    stale_room();
    from_crossfeed(48000);
    from_crossfeed(192000);
    failures();
    joins();
    for (unsigned i = 0; i < sizeof rates / sizeof *rates; ++i) {
        for (int id = ROOM_X; id < ROOM_COUNT; ++id) endings(rates[i], id);
        room_silence(rates[i], ROOM_FIELD);
        room_silence(rates[i], ROOM_STUDIO);
    }
    for (int i = 0; i < 2; ++i) {
        spatial_protection(rates[i]);
        for (int id = ROOM_SPATIAL; id < ROOM_COUNT; ++id) {
            spatial_routing(rates[i], id);
            spatial_dynamics(rates[i], id);
            spatial_tail(rates[i], id);
        }
    }
    stacked_shelves();
    width_changes(0);
    width_changes(180);
    width_changes(310);
    room_reset(48000);
    room_reset(384000);
    intersample(ROOM_X);
    intersample(ROOM_FIELD);
    intersample(ROOM_STUDIO);
    limiter_batches(44100);
    limiter_batches(384000);
    attack(0);
    attack((18 << WIDTH_SHIFT) | WIDTH_SMART);
    for (unsigned i = 0; i < sizeof rates / sizeof *rates; ++i) {
        reverse_delay(rates[i], 0);
        reverse_delay(rates[i], 521);
    }
    for (int via_dry = 0; via_dry <= 1; ++via_dry) {
        reverse_room(ROOM_X, via_dry);
        reverse_room(ROOM_CLASSIC, via_dry);
    }
    effects();
    track(48000, mode(ROOM_COUNT)); /* obsolete room ID */
    quiet();
    assert(!d->room && !d->request);
    stop();
    track(48000, 2 | ROOM_X << ROOM_SHIFT); /* a room bit on ordinary Crossfeed */
    assert(play(1024, .5f) == 1024 && !d->feed.on && !d->room && !d->request);
    for (int i = 0; i < 2048; ++i) assert(pcm[i] == .5f * ((i * 37 % 257) - 128) / 128);
    stop();
    track(32000, mode(1));
    quiet();
    assert(!d->room && !d->request);
    stop();
    assert(!room_prepare(room_key(48000 * 16, ROOM_X))); /* beyond the final half-band stage */
    return 0;
}
