"""A source app's URL mode (docs/internals.md#now-playing-sources): a card app with q2app source=1 names its own
/tmp/q2-<id>.stations in its .play (addon.c stream_poll), and radio.c's player plays the list (radio_stations,
radio_play, q2video -r) as a list of Internet Radio's own; the generic Now Playing (source.c) shows it under the app's
name while radio has the keys (radio_now), with the station's heart."""
import ctypes as C

import pytest

from conftest import O, Config, Game
from test_addon import S_DONE, S_WAIT, World, ap, sm
from test_radio import (FAVS, FEATURED, KEY_BACK_BTN, KEY_FWD_BTN, KEY_PLAY, LAST, Q2VIDEO, STATE, Player, Sp, Widgets,
                        execl, m3u, page, rd)
from test_radio import play as play_featured
from test_source import TRACK, Source, Ui, owner
from test_spotify import minutes

STATIONS = [('Alpha', 'http://a.example/live'), ('Beta', 'https://b.example/128.mp3'), ('Gamma', 'http://c.example/')]
LIST, PLAY = b'/tmp/q2-a.stations', b'/tmp/q2-a.play'


def stations(rows, header=b'#Q2RADIO/1\tstart=1'):
    return header + b'\n' + b''.join(f'{u}\t{n}\n'.encode() for n, u in rows)


class Url:
    """Apps a (Radio App, q2app source=1 unless said) and b (Other, no source) in addon.c's slots, a's .play asking for
    its station list; World's files; stream_poll's passes for an app, each running the start it asked the UI loop for;
    q2video (Player); a library scan's window up when the test says."""
    def __init__(self, fw, body=None, play=b'1 /tmp/q2-a.stations\n', source=1, pid=4242):
        self.fw, self.timers, self.windows = fw, [], set()
        self.world = World(fw, {PLAY: play}, now=500)
        if body is not None:
            self.world.files[LIST] = body
        fw.mock('timer_add', lambda fn, ctx, ms, *_: self.timers.append(fn) or len(self.timers))
        fw.mock('navigator_window_is_exist', lambda name, *_: C.string_at(name) in self.windows)
        for slot, (app, name, src) in enumerate(((b'a', b'Radio App', source), (b'b', b'Other', 0))):
            a = ap(fw).a[slot]
            a.id, a.name, a.source = app, name, src
        ap(fw).n = 2
        self.player = Player(fw, pid)
        self.w, self.toasts, self.ui = Widgets(fw), [], fw.var('source__ui', Ui)
        fw.mock('navigator_to_with_context', lambda name, info, *_: self.toasts.append(C.string_at(info + 8).decode()))
        fw.mock('toolsTimeItoa', minutes)

    def fn(self, name):
        return C.cast(getattr(self.fw.lib, name), C.c_void_p).value

    def poll(self, slot=0):
        """stream_poll's pass for slot's app, then the UI loop running the start it asked for: whether it did."""
        self.fw.fn('addon__stream_poll', None, C.c_void_p)(C.addressof(ap(self.fw).a[slot]))
        asked = [t for t in self.timers if t == self.fn('addon__urls_start')]
        for t in asked:
            self.timers.remove(t)
            C.CFUNCTYPE(C.c_int, C.c_void_p)(t)(None)
        return bool(asked)

    def play(self, body, play=b'2 /tmp/q2-a.stations\n', slot=0):
        """The app's next list and .play, and a pass."""
        self.world.files[LIST] = body
        self.world.files[b'/tmp/q2-%s.play' % ap(self.fw).a[slot].id] = play
        return self.poll(slot)


    def tick(self):
        """The page's timer, the screen on."""
        self.fw.var('g_backlight_status', C.c_ubyte).value = 1
        assert self.fn('source__tick') in self.timers
        return C.CFUNCTYPE(C.c_int, C.c_void_p)(self.fn('source__tick'))(None)

    def shown(self):
        """The page's name, title, artist, album, detail and times, as a station: name, station, artist, song,
        stream."""
        return [self.w.text.get(getattr(self.ui, k), '') for k in ('top', 'title', 'artist', 'album', 'detail',
                                                                   'elapsed', 'remain')]

    def stream(self, raw, ms=500):
        """q2video's q2radio.state, and radio_poll's read of it ms on; then the page's tick."""
        self.world.files[STATE.encode()] = raw
        self.world.ms += ms
        self.fw.fn('radio_poll', None)()
        self.tick()

    def visible(self, w):
        return [a[1] for _, a in self.fw.calls('widget_set_visible') if a[0] == w][-1]

    def images(self, w):
        return [C.string_at(a[1]).decode() for _, a in self.fw.calls('image_base_set_image') if a[0] == w]


def media(fw, key):
    return fw.fn('radio_media', C.c_int, C.c_uint)(key)


# The station plays.

@pytest.mark.parametrize('way, usbvol, mixer, steps, argv', [
    (0, 0, 0, ['player_stop', 'config_outputchannel', 'mclSetPcmMode', 'mclSetMute', 'fork'], [b'plughw:0,0']),
    (1, 0, 0, ['player_stop', 'fork'], [b'plug:bluealsa', b'40']),  # Bluetooth: hciplayer's soft volume, no DAC
    (2, 0, 0, ['player_stop', 'fork'], [b'usb', b'h40']),           # a USB DAC with its own volume
])
def test_the_apps_station_plays_in_q2video_on_the_output_once_the_player_lets_go(fw, way, usbvol, mixer, steps, argv):
    u = Url(fw, stations(STATIONS))
    fw.mock('mclGetOutputWay', lambda *_: way)
    fw.var('g_volume', C.c_ubyte).value = 40
    fw.var('g_usbvol_mode', C.c_ubyte).value = usbvol
    order = []
    for name in ('player_stop', 'config_outputchannel', 'mclSetPcmMode', 'mclSetMute'):
        fw.mock(name, lambda *_, n=name: order.append(n) or 0)
    fw.mock('fw_fork', lambda *_: order.append('fork') or 0)  # the child's side
    fw.mock('child_exit', lambda *_: 0)
    calls = execl(fw)
    assert u.poll()
    assert calls == [[Q2VIDEO, Q2VIDEO, b'-r', argv[0], b'https://b.example/128.mp3', *argv[1:]]]
    assert order[order.index('player_stop'):] == steps


def test_the_list_plays_as_one_of_internet_radio_s_own(fw):
    """Station start, the list behind it for the side buttons, kept as .last; the media keys are radio's."""
    u = Url(fw, stations(STATIONS))
    assert u.poll() and sm(fw).state == S_DONE
    r = rd(fw)
    assert u.player.started == [4242] and (r.pid, r.active, r.at) == (4242, 1, 1) and r.list.stations() == STATIONS
    assert u.world.files[b'/mnt/mmc/Radio/.last'] == m3u(STATIONS[1])
    assert fw.fn('media_owner', C.c_int)() == 3


@pytest.mark.parametrize('start, key, then', [(1, KEY_FWD_BTN, 2), (1, KEY_BACK_BTN, 0), (2, KEY_FWD_BTN, 0),
                                             (0, KEY_BACK_BTN, 2)],
                         ids=['next', 'previous', 'next from the last', 'previous from the first'])
def test_the_side_buttons_step_through_the_apps_list_round_its_ends(fw, start, key, then):
    u = Url(fw, stations(STATIONS, header=b'#Q2RADIO/1\tstart=%d' % start))
    u.poll()
    assert media(fw, key) == 1 and rd(fw).at == then and u.player.keys() == [b'q'] and len(u.player.started) == 2


def test_play_pause_stops_the_apps_station_and_plays_it_again(fw):
    u = Url(fw, stations(STATIONS))
    u.poll()
    assert media(fw, KEY_PLAY) == 1 and u.player.keys() == [b'q'] and rd(fw).pid == 0 and rd(fw).state == b'stopped'
    assert media(fw, KEY_PLAY) == 1 and rd(fw).pid == 4242 and rd(fw).at == 1 and len(u.player.started) == 2


# Whose list, and where.

@pytest.mark.parametrize('slot, play', [
    (0, b'2 /tmp/q2-b.stations\n'),             # another app's
    (0, b'2 /mnt/mmc/Radio/q2-a.stations\n'),   # outside /tmp
    (0, b'2 /tmp/x/../q2-a.stations\n'),        # its own, by a way round
    (1, b'1 /tmp/q2-b.stations\n'),             # its own, from an app without source=1
], ids=['another app s', 'outside tmp', 'dot dot', 'no source'])
def test_a_list_not_the_source_apps_own_is_refused_and_the_station_plays_on(fw, slot, play):
    u = Url(fw, stations(STATIONS))
    u.poll()
    other = stations([('Delta', 'http://d.example/')], header=b'#Q2RADIO/1')
    for path in (b'/tmp/q2-b.stations', b'/mnt/mmc/Radio/q2-a.stations'):
        u.world.files[path] = other
    u.world.files[b'/tmp/q2-%s.play' % ap(fw).a[slot].id] = play
    assert not u.poll(slot)
    assert u.player.started == [4242] and u.player.keys() == [] and rd(fw).list.stations() == STATIONS
    assert b'/tmp/q2-b.stations' not in u.world.names.values()  # never opened


# The file.

@pytest.mark.parametrize('header, plays', [
    (b'#Q2RADIO/1', True), (b'#Q2RADIO/1\tstart=0', True), (b'#Q2RADIO/1\r', True),  # LF, a tab, CRLF
    (b'', False), (b'#Q2RADIO/10', False), (b'#Q2RADIO/2', False), (b'\xef\xbb\xbf#Q2RADIO/1', False),
    (b'#q2radio/1', False), (b'#Q2RADIO/1 start=0', False), (b'#Q2URLS/1', False), (b'#EXTM3U', False),
], ids=['lf', 'tab', 'crlf', 'missing', 'version 10', 'version 2', 'bom', 'lower case', 'a space', 'a url queue', 'm3u'])
def test_the_header_is_exactly_q2radio_1_then_a_tab_a_line_end_or_the_end(fw, header, plays):
    u = Url(fw, stations(STATIONS, header=header))
    assert u.poll()
    assert (u.player.started == [4242]) == plays and rd(fw).list.stations() == (STATIONS if plays else [])


def test_a_header_alone_is_a_list_of_nothing(fw):
    u = Url(fw, b'#Q2RADIO/1')
    u.poll()
    assert u.player.started == [] and rd(fw).list.n == 0


@pytest.mark.parametrize('start, at', [(b'', 0), (b'\tstart=2', 2), (b'\tstart=3', 0), (b'\tstart=-1', 0),
                                       (b'\tstart=x', 0), (b'\tstart=99999999999999999999', 0),
                                       (b'\tstart=-99999999999999999999', 0), (b'\tstart=2\r', 2)],
                         ids=['none', 'the last', 'past the end', 'negative', 'no number', 'too big', 'too small', 'crlf'])
def test_start_out_of_the_list_is_its_first(fw, start, at):
    u = Url(fw, stations(STATIONS, header=b'#Q2RADIO/1' + start))
    u.poll()
    assert rd(fw).at == at and u.player.started == [4242]


def test_start_counts_the_stations_kept(fw):
    rows = [('File', 'file:///mnt/mmc/a.mp3'), ('Card', '/mnt/mmc/Music/a.flac'), *STATIONS]
    u = Url(fw, stations(rows, header=b'#Q2RADIO/1\tstart=2'))
    u.poll()
    assert rd(fw).list.stations() == STATIONS and rd(fw).at == 2


def test_a_station_s_url_is_http_or_https_under_512_bytes(fw):
    long_url = 'http://x.example/' + 'a' * (512 - 17)  # 512 bytes: one too many
    ok_url = 'https://y.example/' + 'b' * (511 - 18)
    rows = [('File', 'file:///mnt/mmc/a.mp3'), ('Card', '/mnt/mmc/Music/a.flac'), ('Rtsp', 'rtsp://r.example/'),
            ('Ftp', 'ftp://f.example/'), ('Caps', 'HTTP://h.example/'), ('Long', long_url), ('Fine', ok_url),
            ('Bare', 'http:/b.example/'), ('Empty', '')]
    u = Url(fw, stations(rows, header=b'#Q2RADIO/1'))
    u.poll()
    assert rd(fw).list.stations() == [('Fine', ok_url)]


def test_a_nameless_station_shows_its_url_and_a_long_name_is_cut_on_a_character(fw):
    """A name is cut at 255 bytes, back to a character's start: 300 bytes of é keep 127 of them (254 bytes). The fields
    after the name are passed over; a name with no character's start in it is none."""
    body = (b'#Q2RADIO/1\r\nhttp://a.example/\r\nhttp://b.example/\t' + 'é'.encode() * 150 + b'\textra\tfields\r\n'
            b'http://c.example/\t\tpast an empty name\n' + b'http://d.example/\t' + b'\x80' * 300 + b'\n'
            b'http://e.example/\t' + b'x' * 255 + b'\n' + b'http://f.example/\t' + b'y' * 256 + b'\n')
    u = Url(fw, body)
    u.poll()
    assert rd(fw).list.stations() == [('http://a.example/', 'http://a.example/'), ('é' * 127, 'http://b.example/'),
                                      ('http://c.example/', 'http://c.example/'), ('http://d.example/', 'http://d.example/'),
                                      ('x' * 255, 'http://e.example/'), ('y' * 255, 'http://f.example/')]


def test_the_first_200_stations_are_kept(fw):
    rows = [(f'S{i}', f'http://s{i}.example/') for i in range(300)]
    u = Url(fw, stations(rows, header=b'#Q2RADIO/1\tstart=250'))
    u.poll()
    assert rd(fw).list.stations() == rows[:200] and rd(fw).at == 0  # start counts in the list kept


def test_the_file_is_read_to_256_kb_and_the_line_cut_there_dropped(fw):
    """Each line padded past its name to 1,500 bytes: the file runs to 300 KB, the cut falls in a line's padding (so
    it would still parse as a station), and that line goes."""
    rows = [(f'S{i}', f'http://s{i:03}.example/') for i in range(200)]
    lines = [f'{u}\t{n}\t'.encode().ljust(1499, b'p') + b'\n' for n, u in rows]
    body = b'#Q2RADIO/1\n' + b''.join(lines)
    assert len(body) > 300_000
    whole = (256 * 1024 - len(b'#Q2RADIO/1\n')) // 1500  # the lines wholly inside 256 KB
    assert (256 * 1024 - len(b'#Q2RADIO/1\n')) % 1500  # and the cut inside the next
    u = Url(fw, body)
    u.poll()
    assert rd(fw).list.stations() == rows[:whole]


@pytest.mark.parametrize('body', [stations([('File', 'file:///x'), ('Long', 'http://l.example/' + 'l' * 600)]),
                                  b'#Q2RADIO/1\n', b'', None], ids=['no station playable', 'none', 'empty', 'no file'])
def test_a_list_with_nothing_playable_leaves_the_station_playing(fw, body):
    u = Url(fw, stations(STATIONS))
    u.poll()
    assert u.play(body if body is not None else b'')
    if body is None:  # gone by the time the start runs
        del u.world.files[LIST]
        u.world.files[PLAY] = b'3 /tmp/q2-a.stations\n'
        assert u.poll()
    assert u.player.started == [4242] and u.player.keys() == [] and rd(fw).pid == 4242
    assert rd(fw).list.stations() == STATIONS and rd(fw).at == 1


def test_the_same_play_again_starts_nothing_and_a_new_seq_starts_the_list_again(fw):
    u = Url(fw, stations(STATIONS))
    assert u.poll()
    assert not u.poll() and u.player.started == [4242]
    assert u.play(stations(STATIONS, header=b'#Q2RADIO/1\tstart=0')) and len(u.player.started) == 2
    assert rd(fw).at == 0 and u.player.keys() == [b'q']  # the one before quit first


@pytest.mark.parametrize('window, game', [(b'updatemusic_page', 0), (b'updatemusic_dialog', 0), (None, 1)],
                         ids=['a scan s page', 'its dialog', 'a card game s sound'])
def test_the_list_waits_out_a_scan_and_a_card_game_s_sound(fw, window, game):
    u = Url(fw, stations(STATIONS))
    gm = fw.var('addon__gm', Game)
    if window:
        u.windows.add(window)
    gm.pid, gm.audio = 77 * game, game
    assert not u.poll() and sm(fw).state == S_WAIT and LIST not in u.world.names.values()
    u.windows.clear()
    gm.pid = gm.audio = 0
    assert u.poll() and u.player.started == [4242]


def test_a_scan_opened_before_the_start_runs_puts_it_off(fw):
    u = Url(fw, stations(STATIONS))
    u.fw.fn('addon__stream_poll', None, C.c_void_p)(C.addressof(ap(fw).a[0]))
    u.windows.add(b'updatemusic_page')  # Update Library opened before the UI loop ran the start
    assert fw.fn('addon__urls_start', C.c_int, C.c_void_p)(None) == 0 and u.player.started == []
    u.windows.clear()
    u.timers.clear()
    assert u.poll() and u.player.started == [4242]


def test_the_station_plays_on_when_the_app_ends(fw):
    """The firmware owns the playback: the app's loop gone (its pid file), the station, its keys and its hold stay."""
    u = Url(fw, stations(STATIONS))
    u.poll()
    a = ap(fw).a[0]
    a.launched = 1
    fw.fn('addon_poll', None)()  # no pid file: not running
    assert rd(fw).pid == 4242 and fw.fn('radio_status', C.c_int)() == 2
    assert media(fw, KEY_FWD_BTN) == 1 and rd(fw).at == 2


# Now Playing: the generic page, the station on it.

PLAYING = b'state=playing\ntitle=Air - Highway Song\ncodec=MP3\nbitrate=128\nat=440000\nerror=\n'  # at: 60 s ago


def test_the_page_opens_under_the_apps_name_on_its_station(fw):
    u = Url(fw, stations(STATIONS))
    u.player.ends = False
    assert u.poll() and u.ui.page and u.ui.slot == 1 and u.ui.name == b'Radio App'
    assert u.shown() == ['Radio App', 'Beta', '', '', 'Connecting…', '', '']
    u.stream(PLAYING)
    assert u.shown() == ['Radio App', 'Beta', 'Air', 'Highway Song', 'MP3 128 kbps', '1:00', '']
    assert fw.fn('source_name', C.c_char_p)() == b'Radio App'  # Classic's title bar (bar_title_of)


def test_the_page_shows_connecting_the_song_a_reconnect_and_an_error_each_in_turn(fw):
    """q2video's state as it goes: connecting (no at=), the sound (at=), a StreamTitle, ffmpeg's next try (at= 0
    again), the sound back, then giving up (state=error, the process gone): the error's reason, no running time."""
    u = Url(fw, stations(STATIONS))
    u.player.ends = False
    u.poll()
    steps = [(b'state=connecting\ntitle=\ncodec=\nbitrate=\nat=0\nerror=\n', ['', '', 'Connecting…', '']),
             (b'state=playing\ntitle=\ncodec=AAC\nbitrate=\nat=440000\nerror=\n', ['', '', 'AAC', '1:00']),
             (PLAYING, ['Air', 'Highway Song', 'MP3 128 kbps', '1:00']),
             (b'state=connecting\ntitle=Air - Highway Song\ncodec=MP3\nbitrate=128\nat=0\nerror=\n',
              ['Air', 'Highway Song', 'Connecting…', '']),
             (PLAYING.replace(b'440000', b'499000').replace(b'Air - Highway Song', b'Station ID'),
              ['', 'Station ID', 'MP3 128 kbps', '0:01'])]
    for raw, want in steps:
        u.stream(raw)
        assert [u.shown()[k] for k in (2, 3, 4, 5)] == want, raw
    u.player.ends = True  # q2video gave up
    u.stream(b'state=error\ntitle=\ncodec=MP3\nbitrate=128\nat=0\nerror=open: Device or resource busy\n')
    assert u.shown()[1:] == ['Beta', '', '', "Can't play: open: Device or resource busy", '', '']
    assert media(fw, KEY_PLAY) == 1 and len(u.player.started) == 2  # Play/Pause: the station again
    u.tick()
    assert u.shown()[4] == 'Connecting…'


@pytest.mark.parametrize('key, then', [(KEY_FWD_BTN, 2), (KEY_BACK_BTN, 0)])
def test_the_page_follows_the_side_buttons_and_play_pause(fw, key, then):
    u = Url(fw, stations(STATIONS))
    u.poll()
    media(fw, key)
    u.tick()
    assert u.shown()[1] == STATIONS[then][0]
    media(fw, KEY_PLAY)
    u.tick()
    assert u.shown()[1:5] == [STATIONS[then][0], '', '', 'Stopped']


@pytest.mark.parametrize('theme, art', [('0', 'stream_radio'), ('1', 'classic_light_station')])
def test_flat_and_classic_show_the_station_its_icon_and_its_heart(fw, theme, art):
    """The station, the song as artist and title, the stream, and the heart, in either layout; the art the row's icon
    never scaled up (flat) or Classic's station cover, slanted."""
    Config(fw, THEME=theme)
    u = Url(fw, stations(STATIONS))
    u.player.ends = False
    u.poll()
    u.stream(PLAYING)
    assert u.ui.ipod == int(theme) and u.shown()[1:5] == ['Beta', 'Air', 'Highway Song', 'MP3 128 kbps']
    assert u.images(u.ui.art)[-1] == art and u.visible(u.ui.heart) == 1 and u.images(u.ui.heart) == ['play_unfav']
    draw = [a[1] for _, a in fw.calls('image_set_draw_type') if a[0] == u.ui.art]
    assert draw[-1] == O['IMAGE_DRAW_SCALE_DOWN']


def test_the_heart_tapped_or_play_pause_held_adds_the_station_then_takes_it_out(fw):
    u = Url(fw, stations(STATIONS))
    u.poll()
    name = C.create_string_buffer(b'sourcenp_page')
    fw.mock('widget_get_prop_str', lambda w, key, default, *_: C.addressof(name) if w == u.ui.page else default)
    tap = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(u.fn('source__heart'))
    hold = fw.fn('radio_hold', C.c_char_p, C.c_void_p)
    tap(None, None)
    assert u.toasts == ['Added to Favourites'] and u.world.files[FAVS.encode()] == m3u(STATIONS[1])
    u.tick()
    u.tick()  # favourites.m3u read again only when the serial moves
    assert u.images(u.ui.heart) == ['play_unfav', 'play_fav']
    assert hold(u.ui.page) == b'Removed from Favourites' and u.world.files[FAVS.encode()] == b'#EXTM3U\n'
    u.tick()
    assert u.images(u.ui.heart)[-1] == 'play_unfav'
    assert hold(u.ui.page) == b'Added to Favourites'


def test_the_heart_rewrites_favourites_whole_so_a_reader_sees_old_or_new(fw):
    """m3u_write: the list goes to favourites.m3u.tmp, synced, then renamed over it; favourites.m3u itself is never
    opened to write."""
    u = Url(fw, stations(STATIONS))
    u.world.files[FAVS.encode()] = m3u(STATIONS[0])
    u.poll()
    assert fw.fn('radio_fav', C.c_char_p)() == b'Added to Favourites'
    assert FAVS.encode() not in u.world.written and u.world.written[FAVS.encode() + b'.tmp'] == m3u(*STATIONS[:2])
    assert u.world.of('rename')[-1] == (FAVS.encode() + b'.tmp', FAVS.encode())
    assert fw.calls('fw_fsync')


def test_the_heart_is_the_station_s_alone(fw):
    """A page showing an app's own sound has no heart, and holding Play/Pause on it saves nothing."""
    src = Source(fw)
    src.state(b'fm', TRACK)
    src.poll()
    w = Widgets(fw)
    fw.fn('source_open', None, C.c_int, C.c_char_p)(src.slot[b'fm'], b'FM Box')
    ui = fw.var('source__ui', Ui)
    assert [a[1] for _, a in fw.calls('widget_set_visible') if a[0] == ui.heart][-1] == 0 and w.text[ui.title] == 'Song'
    name = C.create_string_buffer(b'sourcenp_page')
    fw.mock('widget_get_prop_str', lambda *_: C.addressof(name))
    assert fw.fn('radio_hold', C.c_char_p, C.c_void_p)(ui.page) is None and fw.fn('radio_fav', C.c_char_p)() is None


def test_the_page_and_its_keys_work_on_after_the_app_ends(fw):
    u = Url(fw, stations(STATIONS))
    u.player.ends = False
    u.poll()
    ap(fw).a[0].launched = 1
    fw.fn('addon_poll', None)()  # its loop gone
    u.stream(PLAYING)
    assert u.shown()[:5] == ['Radio App', 'Beta', 'Air', 'Highway Song', 'MP3 128 kbps']
    on_top = C.create_string_buffer(b'sourcenp_page')
    fw.mock('window_manager_get_top_window', lambda *_: 1)
    fw.mock('widget_get_prop_str', lambda w, k, default, *_: C.addressof(on_top) if C.string_at(k) == b'name' else default)
    u.player.ends = True  # q2video quits when told
    fw.fn('media_key', None, C.c_uint)(KEY_FWD_BTN)
    assert rd(fw).at == 2 and u.player.keys() == [b'q']


def test_on_the_page_the_keys_are_the_station_s_not_the_app_s_whose_page_it_is(fw):
    """An app both plays its own sound and hands over stations: once its station plays, the page shows the station and
    Play/Pause and the side buttons on it are radio's (radio_media), none sent to the app."""
    src = Source(fw)
    src.state(b'fm', TRACK)
    src.poll()
    Widgets(fw)
    fw.fn('source_open', None, C.c_int, C.c_char_p)(src.slot[b'fm'], b'FM Box')
    player = Player(fw, ends=False)
    fw.mock('fw_sendto', src.sendto)
    src.world.files[b'/tmp/q2-fm.stations'] = stations(STATIONS)
    src.world.files[b'/tmp/q2-fm.play'] = b'1 /tmp/q2-fm.stations\n'
    src.poll()
    fw.fn('addon__urls_start', C.c_int, C.c_void_p)(None)
    assert player.started == [4242] and src.to(b'fm') == [b's'] and owner(fw) == 3
    assert fw.fn('source_name', C.c_char_p)() == b'FM Box'
    on_top = C.create_string_buffer(b'sourcenp_page')
    fw.mock('window_manager_get_top_window', lambda *_: 1)
    fw.mock('widget_get_prop_str', lambda w, k, default, *_: C.addressof(on_top) if C.string_at(k) == b'name' else default)
    for k in (KEY_FWD_BTN, KEY_BACK_BTN):
        fw.fn('media_key', None, C.c_uint)(k)
    assert src.to(b'fm') == [b's'] and rd(fw).at == 1 and len(player.started) == 3


def test_one_owner_at_a_time_across_url_mode_an_apps_sound_spotify_and_local_music(fw):
    """Each start stops the one before: an app's stations (tuner), another app's own sound (fm), Spotify and a local
    track, round and back."""
    src = Source(fw, tuner=b'name=Tuner\nsource=1\n')
    a = ap(fw).a[src.slot[b'tuner']]
    src.world.files[a.pid] = b'1'
    a.launched = 1
    player = Player(fw, ends=False)
    fw.mock('fw_sendto', src.sendto)
    seq = [0]

    def tune():
        seq[0] += 1
        src.world.files[b'/tmp/q2-tuner.stations'] = stations(STATIONS)
        src.world.files[b'/tmp/q2-tuner.play'] = b'%d /tmp/q2-tuner.stations\n' % seq[0]
        src.poll()
        fw.fn('addon__urls_start', C.c_int, C.c_void_p)(None)
        assert rd(fw).active and rd(fw).owner == b'Tuner' and owner(fw) == 3

    def quits():
        return [d for p, d, _ in src.sent if p == b'/tmp/q2radio.sock'].count(b'q')

    src.state(b'fm', TRACK)
    src.poll()
    assert owner(fw) == 4
    tune()
    assert src.to(b'fm') == [b's'] and len(player.started) == 1  # the app's sound let go first
    src.poll()  # it says paused
    src.state(b'fm', TRACK)  # and plays again
    src.poll()
    assert owner(fw) == 4 and not rd(fw).active and quits() == 1
    tune()
    assert src.to(b'fm') == [b's', b's']
    sp = fw.var('spotify__sp', Sp)
    fw.mock('fw_access', lambda *_: 0)
    fw.fn('spotify__spot_launch', None)()
    src.world.files[b'/tmp/q2-librespot.state'] = b'state=playing\ntrack=1\n'
    src.world.ms += 500
    fw.fn('spot_poll', None)()
    assert owner(fw) == 2 and not rd(fw).active and quits() == 2
    tune()
    assert (b'/tmp/q2-librespot.sock', b's') in [s[:2] for s in src.sent] and sp.local
    stops = len(fw.calls('player_stop'))
    fw.fn('ringnav_start_player', C.c_int)()  # a local track
    assert owner(fw) == 1 and not rd(fw).active and quits() == 3
    tune()
    assert len(fw.calls('player_stop')) > stops and len(player.started) == 4


def test_internet_radio_s_own_station_and_an_apps_list_take_over_from_each_other(fw):
    """A Featured station, then an app's list (the station quit first), then a Featured row again: one station at a
    time, each list's own side buttons, and the page named for whose list it is."""
    p = page(fw)
    player = play_featured(fw, p, 0)
    fw.var('g_backlight_status', C.c_ubyte).value = 1

    def name():
        p.run('source__tick')
        return fw.fn('source_name', C.c_char_p)()
    assert name() == b'Internet Radio' and rd(fw).owner == b''
    a = ap(fw).a[0]
    a.id, a.name, a.source = b'tuner', b'Tuner', 1
    ap(fw).n = 1
    p.card.files['/tmp/q2-tuner.stations'] = stations(STATIONS)
    p.card.files['/tmp/q2-tuner.play'] = b'1 /tmp/q2-tuner.stations\n'
    fw.fn('addon__stream_poll', None, C.c_void_p)(C.addressof(a))
    p.run('addon__urls_start')
    assert player.keys() == [b'q'] and player.started == [4242, 4242] and rd(fw).owner == b'Tuner'
    assert name() == b'Tuner' and [n for n, _ in rd(fw).list.stations()] == [n for n, _ in STATIONS]
    p.rows('station_click')[2]()  # Featured, still under the page
    assert player.keys() == [b'q', b'q'] and len(player.started) == 3 and rd(fw).owner == b''
    assert name() == b'Internet Radio' and [n for n, _ in rd(fw).list.stations()] == FEATURED and rd(fw).at == 2


@pytest.mark.parametrize('after', [0, 1, 250, 499])
def test_a_play_written_any_time_forks_q2video_within_one_poll(fw, after):
    """The loop's pass every ADDON_POLL_MS (500) reads .play, and the start it asks for runs on the same UI loop pass:
    from the write to the fork is at most 500 ms, whenever in the poll's period the app writes."""
    u = Url(fw, stations(STATIONS), play=b'')
    a = ap(fw).a[0]
    a.launched = 1
    u.world.files[a.pid] = b'1'
    fw.fn('addon_poll', None)()  # polled, nothing to play
    u.world.ms += after
    u.world.files[b'/tmp/q2-a.play'] = b'1 /tmp/q2-a.stations\n'
    wrote = u.world.ms
    while not u.player.started:
        u.world.ms += 10
        fw.fn('addon_poll', None)()
        for t in [t for t in u.timers if t == u.fn('addon__urls_start')]:
            u.timers.remove(t)
            C.CFUNCTYPE(C.c_int, C.c_void_p)(t)(None)
        assert u.world.ms - wrote <= 500
    assert u.world.ms - wrote == -((after - 500) // 10) * 10  # the first pass a period on, in 10 ms steps
