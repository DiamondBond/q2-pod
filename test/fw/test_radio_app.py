"""A source app's URL mode (docs/internals.md#now-playing-sources): a card app with q2app source=1 names its own
/tmp/q2-<id>.stations in its .play (addon.c stream_poll), and radio.c's player plays the list (radio_stations,
radio_play, q2video -r) as a list of Internet Radio's own."""
import ctypes as C

import pytest

from conftest import Game
from test_addon import S_DONE, S_WAIT, World, ap, sm
from test_radio import KEY_BACK_BTN, KEY_FWD_BTN, KEY_PLAY, LAST, Q2VIDEO, Player, execl, m3u, rd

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
