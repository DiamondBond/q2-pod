"""patch/source.c (docs/internals.md#now-playing-sources): a card app whose q2app says source=1 ("source" in
/tmp/q2-addon.caps) as Now Playing's source: its /tmp/q2-<id>.state as poll_one reads it, p, P, s, n and b on its
/tmp/q2-<id>.sock, its output in /tmp/q2-<id>.out; the output, the timers and the keys taken from local music, Spotify
and a station and given back to them (media_yield); a crashed one let go; and its Now Playing page, flat and Classic."""
import ctypes as C
import re

import pytest

from conftest import O, ROOT
from test_addon import ap, card, scan
from test_radio import mixer  # noqa: F401  mixer: USB_MIXER, for a USB DAC's volume

KEY_PLAY, KEY_FWD_BTN, KEY_BACK_BTN = O['KEY_PLAY'], O['KEY_FWD_BTN'], O['KEY_BACK_BTN']
STOPPED, PLAYING, PAUSED = 1, 2, 3  # mclGetPlayStatus
VOLUME = 40
TRACK = b'state=playing\ntitle=Song\nartist=Singer\nalbum=Record\nduration=200000\nposition=5000\nat=1000000\n'
PAUSED_TRACK = TRACK.replace(b'playing', b'paused')
FM, FM_SOCK, SINK = b'/tmp/q2-fm', b'/tmp/q2-fm.sock', b'/tmp/q2sink.sock'


class Src(C.Structure):
    _fields_ = [*((n, C.c_int) for n in 'slot sock playing paused local gave'.split()),
                *((n, C.c_uint) for n in 'alive_at duration position cover'.split()), ('at', C.c_ulonglong),
                ('id', C.c_char * 16), ('track', C.c_char * 64),
                ('title', C.c_char * 256), ('artist', C.c_char * 256), ('album', C.c_char * 256), ('codec', C.c_char * 16),
                ('bitrate', C.c_char * 16)]


class Source:
    """A card whose fm says source=1 and whose other says what `other` says, both running (their loops' pid files
    there) and any further apps on the card; the local player's status, the output's way, every datagram sent, which
    apps' sockets take a connection, and addon_poll as the UI loop runs it. An app told s pauses pause_after ms later
    (None: it never does)."""
    def __init__(self, fw, status=STOPPED, way=0, other=b'name=Other\n', pause_after=0, **more):
        self.fw, self.status, self.way, self.sent, self.pause_after = fw, status, way, [], pause_after
        self.alive, self.due = {}, {}
        self.world = card(fw, fm=b'name=FM Box\nsource=1\n', other=other, **more)
        scan(fw)
        self.slot = {a.id: i for i, a in enumerate(ap(fw).a[:ap(fw).n])}
        for app in (b'fm', b'other'):
            a = ap(fw).a[self.slot[app]]
            self.world.files[a.pid] = b'1'
            a.launched = 1
        fw.var('g_volume', C.c_ubyte).value = VOLUME
        fw.mock('mclGetOutputWay', lambda *_: self.way)
        fw.mock('mclGetPlayStatus', lambda *_: self.status)
        fw.mock('fw_socket', lambda *_: 7)
        fw.mock('fw_sendto', self.sendto)
        fw.mock('fw_connect', lambda fd, to, *_: 0 if self.alive.get(C.string_at(to + 2), True) else -1)
        fw.mock('sleep_ms', self.sleep)

    def sendto(self, s, data, n, flags, to, *_):
        path, data = C.string_at(to + 2), C.string_at(data, n)
        self.sent.append((path, data, flags))
        app = re.fullmatch(rb'/tmp/q2-(.+)\.sock', path)
        if app and data == b's' and self.pause_after is not None:
            self.due[app[1]] = self.world.ms + self.pause_after
            self.sleep(0)
        return n

    def sleep(self, ms, *_):
        self.world.ms += ms
        for app, at in list(self.due.items()):
            if self.world.ms >= at:
                del self.due[app]
                raw = self.world.files.get(b'/tmp/q2-%s.state' % app, b'')
                self.state(app, raw.replace(b'state=playing', b'state=paused'))

    def state(self, app, raw):
        self.world.files[b'/tmp/q2-%s.state' % app] = raw

    def poll(self, ms=500):
        self.world.ms += ms
        self.fw.fn('addon_poll', None)()

    def to(self, app):
        return [d for p, d, _ in self.sent if p == b'/tmp/q2-%s.sock' % app]

    def holds(self):
        return [a[:3] for _, a in self.fw.calls('reset_poweroptions_timer')]


def playing(fw, **kw):
    """fm the source, playing TRACK."""
    src = Source(fw, **kw)
    src.state(b'fm', TRACK)
    src.poll()
    return src


def owner(fw):
    return fw.fn('media_owner', C.c_int)()


def key(fw, k):
    fw.fn('media_key', None, C.c_uint)(k)


def src_(fw):
    return fw.var('source__src', Src)


def test_the_caps_name_the_feature(fw):
    src = Source(fw)
    assert b'source' in src.world.written[b'/tmp/q2-addon.caps.tmp'].split()


# Taking the output, and giving it back.

def test_an_app_playing_over_local_music_stops_it_readies_the_dac_and_owns_the_keys(fw):
    src = Source(fw, status=PAUSED)
    fw.var('g_headset_output', C.c_ubyte).value = 1
    src.state(b'fm', TRACK)
    src.poll()
    take = [n for n, _ in fw.calls() if n in ('player_stop', 'config_outputchannel', 'mclSetPcmMode', 'mclSetMute')]
    assert take == ['player_stop', 'config_outputchannel', 'mclSetPcmMode', 'mclSetMute']  # hciplayer holds it paused
    assert [a[:2] for _, a in fw.calls('config_outputchannel')] == [(1, 2)] and [a[0] for _, a in fw.calls('mclSetMute')] == [0]
    assert owner(fw) == 4
    src.poll()
    assert len(fw.calls('player_stop')) == len(fw.calls('mclSetPcmMode')) == 1  # once a start, not a poll


def test_stopped_local_music_is_not_stopped_again(fw):
    playing(fw, status=STOPPED)
    assert not fw.calls('player_stop') and len(fw.calls('mclSetPcmMode')) == 1


# A crash.

def test_a_source_whose_socket_refuses_is_let_go_at_its_check_and_not_taken_again(fw):
    """Its loop up, the app gone: the socket's check, every SRC_ALIVE_MS while it plays, lets it go; its file saying
    playing takes nothing until it says something else first."""
    src = playing(fw)
    src.alive[FM_SOCK] = False
    src.poll(9000)
    assert owner(fw) == 4  # not checked again yet
    src.poll(1000)
    holds, stops = len(src.holds()), len(fw.calls('mclSetPcmMode'))
    key(fw, KEY_PLAY)
    assert owner(fw) == 1 and src.to(b'fm') == [] and len(fw.calls('player_play_pause')) == 1
    src.alive[FM_SOCK] = True
    src.poll()
    assert owner(fw) == 1 and len(src.holds()) == holds and len(fw.calls('mclSetPcmMode')) == stops
    src.state(b'fm', b'state=stopped\n')
    src.poll()
    src.state(b'fm', TRACK)
    src.poll()
    assert owner(fw) == 4


def test_a_stale_playing_file_whose_socket_refuses_takes_nothing(fw):
    src = Source(fw, status=PLAYING)
    src.alive[FM_SOCK] = False
    src.state(b'fm', TRACK)
    src.poll()
    assert owner(fw) == 1 and not fw.calls('player_stop') and src.holds() == []


# Only a source's own files.

def test_an_app_without_the_key_playing_is_never_a_source(fw):
    src = Source(fw)
    src.state(b'other', TRACK)
    src.poll()
    key(fw, KEY_PLAY)
    assert owner(fw) == 1 and not fw.calls('mclSetPcmMode') and src.holds() == [] and src.to(b'other') == []
    assert b'/tmp/q2-other.out' not in src.world.files and b'/tmp/q2-fm.out' in src.world.files


# A malformed file.

def test_an_oversized_state_file_is_read_to_its_cut(fw):
    """poll_one reads 1,534 bytes: a key past them is absent (Q2_FW_SANITIZE=1: nothing past the buffer read)."""
    src = Source(fw)
    src.state(b'fm', b'state=playing\nartist=Early\npad=' + b'x' * 1600 + b'\ntitle=Late\n')
    src.poll()
    assert owner(fw) == 4 and src_(fw).artist == b'Early' and src_(fw).title == b''


# The output.

@pytest.mark.parametrize('way, usbvol, level, out', [
    (0, 0, 0, b'plughw:0,0 h40\n'),              # the jack: the DAC applies the volume
    (1, 0, 0, b'plug:bluealsa 40\n'),            # Bluetooth: headset_gain, applied by q2video
    (2, 0, 0, b'usb h40\n'),                     # a USB DAC with its own volume
    (2, 1, -2, b'usb 40\n'),                     # a variable USB volume on one with none: soft
])
def test_the_out_file_names_the_output_whether_it_plays_or_not(fw, mixer, way, usbvol, level, out):
    fw.var('g_usbvol_mode', C.c_ubyte).value = usbvol
    mixer.value = level
    src = Source(fw, way=way)
    src.poll()
    assert src.world.files[b'/tmp/q2-fm.out'] == out and ('rename', b'/tmp/q2-fm.out.tmp', b'/tmp/q2-fm.out') in src.world.log
    assert [s for s in src.sent if s[0] == SINK] == []  # nothing plays: no sink to tell


def test_an_output_change_while_it_plays_rewrites_the_out_file_once_and_tells_the_sink(fw):
    src = playing(fw)
    renames = len(src.world.of('rename'))
    src.way = 1
    gain = fw.fn('headset_gain', C.c_int)()
    src.poll()
    src.poll()
    assert src.world.files[b'/tmp/q2-fm.out'] == b'plug:bluealsa %d\n' % gain
    assert src.world.of('rename')[renames:] == [(b'/tmp/q2-fm.out.tmp', b'/tmp/q2-fm.out')]
    assert [d for p, d, _ in src.sent if p == SINK] == [b'v' + bytes([gain])]


# Power.

@pytest.mark.parametrize('state, held', [(b'playing', True), (b'paused', False), (b'stopped', False)])
def test_standby_and_the_dac_are_held_only_while_it_plays(fw, state, held):
    src = Source(fw)
    dacoff = fw.var('fw_ctx_g_dacoff_time', C.c_int)
    src.state(b'fm', TRACK)
    src.poll()
    src.state(b'fm', TRACK.replace(b'playing', state))
    holds = len(src.holds())
    dacoff.value = 25
    src.poll()
    src.poll()
    assert src.holds()[holds:] == ([(1, 1, 0)] * 2 if held else [])  # never the screen's (its third argument)
    assert dacoff.value == (0 if held else 25)


# Now Playing.

def test_the_code_names_no_card_app():
    """source.c's strings name no app (its files are /tmp/q2-<id>.*, the id the card's), and nothing in patch/ names
    q2-radio."""
    code = (ROOT/'patch'/'source.c').read_text()
    strings = re.findall(r'"((?:[^"\\]|\\.)*)"', re.sub(r'/\*.*?\*/', '', code, flags=re.S))
    assert strings and not [s for s in strings if re.search(r'radio|spotify|librespot|deck|podcast|q2-[a-z]', s, re.I)]
    assert not [p.name for p in ROOT.glob('patch/*') if p.is_file() and 'q2-radio' in p.read_text(errors='replace')]
