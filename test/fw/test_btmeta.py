"""patch/btmeta.c: with Bluetooth on, /tmp/q2-bt/nowplaying holds the record q2mpris sends (patch/mpris.c, whose
test/mpris.py writes the same lines), written whole when the track, the status or the position changes."""
import ctypes as C
import struct

import pytest

from conftest import O, Config, Files
from test_headset import links, status_callback, stock_status  # noqa: F401
from test_onlinematch import Queue, records  # noqa: F401  the play queue and its songs

FILE = '/tmp/q2-bt/nowplaying'
PLAYING, PAUSED = 2, 3  # mclGetPlayStatus
ARTIST = 'Tran' + 'é' * 97  # 'Tran' and 100 é cut at 199 bytes, then back to a whole character


def record(status, position, now, title='Moment s Notice', track=1):
    return (f'status={status}\ntitle={title}\nartist={ARTIST}\nalbum=Blue Train\ngenre=Jazz\n'
            f'duration=200000\ntrack={track}\nposition={position}\nnow={now}\n').encode()


def test_the_record_is_written_whole_on_a_change(fw, mcl, records):
    files, now = Files(fw), {'ms': 10000, 'status': PLAYING, 'sec': 5}
    fw.mock('time_now_ms', lambda *_: now['ms'])
    fw.mock('fw_clock_gettime', lambda which, t, *_: struct.pack_into('<qq', (C.c_char * 16).from_address(t), 0,
                                                                        now['ms'] // 1000, now['ms'] % 1000 * 1000000))
    fw.mock('mclGetPlayStatus', lambda *_: now['status'])
    fw.mock('player_playtime_and_length', lambda s, t, *_: C.memmove(s, struct.pack('<i', now['sec']), 4)
            and C.memmove(t, struct.pack('<i', 200), 4) and 0)
    info = fw.var('fw_ctx_g_play_id3_info', C.c_char * 2716)
    for field, text in ((O['ID3_TITLE'], 'Moment\x02s Notice'), (O['ID3_ARTIST'], 'Tran' + 'é' * 100),
                        (O['ID3_ALBUM'], 'Blue Train'), (0x604, 'Jazz')):
        C.memmove(C.addressof(info) + field, text.encode() + b'\0', len(text.encode()) + 1)
    Queue(fw, mcl, [records.song(b'/mnt/mmc/A/01 Blue Train.flac'), records.song(b'/mnt/mmc/A/02 Moment.flac')])
    bt = fw.var('g_bluetoothflag', C.c_ubyte)
    poll, seek = fw.fn('btmeta_poll', None), fw.fn('btmeta_seek', None, C.c_int)

    def look(ms=250, **change):
        now.update(change)
        now['ms'] += ms
        poll()
        return files.files.pop(FILE, None)

    assert look() is None  # Bluetooth off
    bt.value = 1
    assert look() == record('Playing', 5000, 10500)
    assert look(ms=100) is None  # four a second at most
    assert look(ms=1900, sec=7) is None  # playing on as expected
    assert look(sec=12) == record('Playing', 12000, 12750)  # a seek
    assert look(status=PAUSED) == record('Paused', 12000, 13000)
    assert look(ms=5000) is None  # paused: the position stays
    seek(60)
    assert look() == record('Paused', 60000, 18250)  # stock still reports 12 until Play
    assert look() is None
    assert look(status=PLAYING, sec=60) == record('Playing', 60000, 18750)
    info[O['ID3_TITLE']] = b'\0'
    mcl.pos = 1
    assert look(sec=0) == record('Playing', 0, 19000, title='02 Moment.flac', track=2)  # no title: the file's name
    bt.value = 0
    assert look() is None
    bt.value = 1
    assert look() == record('Playing', 0, 19500, title='02 Moment.flac', track=2)  # written again on Bluetooth's return


TRACK_FIELDS = ('track', 'tracks', 'length', 'title', 'artist', 'album', 'genre')


class Track(C.Structure):  # btctl_notify_track_changed's
    _fields_ = [(n, C.c_int if i < 3 else C.c_char_p) for i, n in enumerate(TRACK_FIELDS)]


NOBODY = (-1, -1, -1, b'Q2 Pod', None, None, None)
SONG = (3, 12, 200, b'Moment s Notice', b'John Coltrane', b'Blue Train', b'Jazz')
CAR, HOME = '1A:2B:3C:4D:5E:6F', 'AA:BB:CC:DD:EE:FF'


class Receiver:
    """What bluetoothd was last sent, through stock's sendBtHeadsetPlayInfo (its call hooked) or the payload's own."""
    def __init__(self, fw, **config):
        self.fw, self.sent, self.now = fw, [], 10000
        self.config, self.files = Config(fw, **config), Files(fw)
        fw.mock('time_now_ms', lambda *_: self.now)
        fw.mock('mclGetPlayStatus', lambda *_: PLAYING)
        fw.mock('player_playtime_and_length', lambda s, t, *_: C.memmove(t, struct.pack('<i', 200), 4) and 0)
        fw.mock('btctl_notify_track_changed', lambda t, *_: self.sent.append(
            tuple(getattr(Track.from_address(t), n) for n in TRACK_FIELDS)))
        fw.mock('sendBtHeadsetPlayInfo', lambda *_: self.track_starts() or 1)
        info = fw.var('fw_ctx_g_play_id3_info', C.c_char * 2716)
        for field, text in ((O['ID3_TITLE'], b'Moment s Notice'), (O['ID3_ARTIST'], b'John Coltrane'),
                            (O['ID3_ALBUM'], b'Blue Train'), (0x604, b'Jazz')):
            C.memmove(C.addressof(info) + field, text + b'\0', len(text) + 1)
        fw.var('g_bluetoothflag', C.c_ubyte).value = 1
        self.codec = fw.var('fw_ctx_bt_showcoding', C.c_int)
        self.codec.value = 1

    def track_starts(self):
        song = Track(*SONG)
        self.fw.fn('ringnav_bt_track', None, C.c_void_p)(C.addressof(song))

    def poll(self, ms=250):
        """One pass: what was sent to bluetoothd in it, and q2mpris's record if it was written."""
        self.sent.clear()
        self.now += ms
        self.fw.fn('btmeta_poll', None)()
        return self.sent[:], self.files.files.pop(FILE, None)


def named(record):
    return any(word in record for word in (b'Moment', b'Coltrane', b'Blue Train', b'Jazz', b'200000'))


def test_a_device_with_hide_track_info_on_gets_q2_pod_alone_from_both_senders(fw):
    r = Receiver(fw, BTH1A2B3C4D5E6F=1)
    links(fw, (3, CAR))
    sent, record = r.poll()  # bluetoothd may hold a track from before the link
    assert sent == [NOBODY]
    assert record.startswith(b'status=Playing\ntitle=Q2 Pod\nartist=\nalbum=\ngenre=\nduration=0\ntrack=0\n')
    assert r.poll() == ([], None)  # sent once
    r.track_starts()
    assert r.sent == [NOBODY]


def test_any_other_device_gets_the_track_as_stock_sent_it_and_nothing_more(fw):
    r = Receiver(fw, BTH1A2B3C4D5E6F=1)
    links(fw, (3, HOME))
    sent, record = r.poll()
    assert sent == [] and named(record)
    r.track_starts()
    assert r.sent == [SONG]


def test_another_device_is_sent_its_own_answer_without_waiting_for_a_track(fw):
    r = Receiver(fw, BTH1A2B3C4D5E6F=1)
    links(fw, (3, HOME))
    r.poll()
    links(fw, (3, CAR))
    r.track_starts()  # before the poll has seen the car
    assert r.sent == [NOBODY]
    sent, record = r.poll()
    assert sent == [] and not named(record)  # the track hook already hid the title
    links(fw, (3, HOME))
    r.codec.value = 0  # stock's send does nothing yet
    assert r.poll() == ([], None)
    r.codec.value = 1
    sent, record = r.poll()
    assert sent == [SONG] and named(record)


def test_the_last_device_s_answer_holds_while_none_is_connected(fw):
    r = Receiver(fw, BTH1A2B3C4D5E6F=1)
    links(fw, (3, CAR))
    r.poll()
    links(fw, (5, CAR))  # connecting again
    assert r.poll() == ([], None)
    r.track_starts()
    assert r.sent == [NOBODY]


def test_a_link_change_refreshes_both_senders_even_during_the_poll_delay(fw, stock_status):
    r = Receiver(fw, BTH1A2B3C4D5E6F=1)
    links(fw, (3, HOME))
    assert named(r.poll()[1])
    links(fw, (3, CAR))
    status_callback(fw)(3, CAR.encode(), None, None)
    sent, record = r.poll(ms=1)
    assert sent == [NOBODY] and not named(record)
    assert r.poll(ms=1) == ([], None)


def bluetooth_page(fw):
    from test_nav_painters import MINIMAL, settings_page
    ui, win, view, settings, build = settings_page(fw, MINIMAL, 'bluetooth_page', 'scroll_view_bluetooth', 7)
    fw.mock('stock_btrows_trampoline', build)
    fw.var('bt_linkstatus', C.c_ubyte).value = 1
    return ui, win, view


@pytest.mark.parametrize('hidden', [True, False])
def test_a_track_start_between_two_clicks_does_not_leave_the_wrong_title(fw, hidden):
    from test_nav_painters import click
    ui, win, view = bluetooth_page(fw)
    r = Receiver(fw, BTH1A2B3C4D5E6F=int(hidden))
    links(fw, (3, CAR))
    r.poll()
    fw.mock('write_int_config', lambda v, section, key, *_: r.config.values.update({C.string_at(key): str(v).encode()}) or 0)
    fw.fn('ringnav_btrows', C.c_int, C.c_void_p, C.c_void_p)(win.addr, None)
    item = view.children[8]
    click(ui, item)
    r.track_starts()
    assert r.sent[-1] == (SONG if hidden else NOBODY)
    click(ui, item)
    assert r.poll(ms=1) == ([NOBODY if hidden else SONG], None)
    assert r.poll() == ([], None)


def test_the_row_turns_it_on_and_off_for_the_device_connected(fw):
    from test_nav_painters import click, label_of, switch
    ui, win, view = bluetooth_page(fw)
    r = Receiver(fw)
    write = lambda v, section, key, *_: r.config.values.update({C.string_at(key): str(v).encode()}) or 0  # noqa: E731
    fw.mock('write_int_config', write)
    links(fw, (3, CAR))
    r.poll()
    fw.fn('ringnav_btrows', C.c_int, C.c_void_p, C.c_void_p)(win.addr, None)
    item = view.children[8]
    assert ui.text(label_of(item)) == 'Hide Track Info' and switch(item) == 'switch_off' and item.box[3] == 78
    assert ui.text(label_of(view.children[9])) == 'Headset Button Test'
    click(ui, item)
    assert switch(item) == 'switch_on' and r.config.values[b'BTH1A2B3C4D5E6F'] == b'1'
    sent, record = r.poll()
    assert sent == [NOBODY] and not named(record)
    click(ui, item)
    assert switch(item) == 'switch_off' and r.config.values[b'BTH1A2B3C4D5E6F'] == b'0'
    sent, record = r.poll()
    assert sent == [SONG] and named(record)
    fw.mock('write_int_config', lambda *_: -1)  # the switch never says more than was saved
    click(ui, item)
    assert switch(item) == 'switch_off' and r.poll() == ([], None)
    links(fw)  # gone with the page still open
    fw.mock('write_int_config', write)
    click(ui, item)
    assert switch(item) == 'switch_off' and r.config.values[b'BTH1A2B3C4D5E6F'] == b'0'


def test_no_row_without_a_connected_device_s_address(fw):
    ui, win, view = bluetooth_page(fw)
    Receiver(fw)
    links(fw, (5, CAR))
    fw.fn('ringnav_btrows', C.c_int, C.c_void_p, C.c_void_p)(win.addr, None)
    assert not any(ui.text(w) == 'Hide Track Info' for w in view.walk())
