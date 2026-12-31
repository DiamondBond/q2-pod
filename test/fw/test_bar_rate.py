"""Show Sample Rate on the Q2 (patch/samplerate.c in the firmware's build): the live reading's two questions that
test/unit/test_samplerate.py's host build answers with a stub (is the output Bluetooth, is the playing song DSD), the
text the status bar's tick keeps and where the bar's paint puts that text. That file has the parsing and the text
themselves."""
import ctypes as C

import pytest

from test_headset import source
from test_nav_playing import CLASSIC, MINIMAL, MODERN, STATUS_GAP, Bar, Canvas, bar_title, st, theme, ui, window  # noqa: F401 (fixtures)
from test_onlinematch import Queue, records  # noqa: F401  the play queue and its songs

HEADPHONE, BLUETOOTH, USB = 0, 1, 2  # mclGetOutputWay


def pcm_files(card, dev, rate, fmt, state):
    """An open playback PCM's two files in /proc/asound, {path: text}."""
    at = b'/proc/asound/card%d/pcm%dp/sub0/' % (card, dev)
    return {at + b'hw_params': b'access: RW_INTERLEAVED\nformat: %s\nrate: %d (%d/1)\n' % (fmt, rate, rate),
            at + b'status': b'state: %s\n' % state}


class Pcm:
    """Card 0's playback PCM as /proc/asound shows it open at a rate and format, RUNNING; no other card. The output
    way is the headphone jack's until a test sets another. An open's first read gives its file, the next 0."""
    def __init__(self, fw, rate=44100, fmt=b'S32_LE'):
        self.rate, self.fmt, self.way, self.open, self.fds = rate, fmt, HEADPHONE, {}, 2
        fw.mock('fw_open', self.opened)
        fw.mock('fw_read', self.read)
        fw.mock('fw_close', lambda fd, *_: self.open.pop(fd, None) and 0)
        fw.mock('mclGetOutputWay', lambda *_: self.way)
        fw.mock('mclGetPlayStatus', lambda *_: 2)
        self.now = fw.fn('sr_now', C.c_int, C.c_int, C.c_char_p, C.c_uint)

    def files(self):
        return pcm_files(0, 0, self.rate, self.fmt, b'RUNNING')

    def opened(self, path, *_):
        text = self.files().get(C.string_at(path))
        if text is None:
            return -1
        self.fds += 1
        self.open[self.fds] = [text]
        return self.fds

    def read(self, fd, buf, size, *_):
        data = self.open[fd].pop()[:size] if self.open[fd] else b''
        C.memmove(buf, data, len(data))
        return len(data)

    def text(self, mode=1):
        """The bar's text for a read: sr_now's answer is its length, and it leaves no file open behind it."""
        buf = C.create_string_buffer(16)
        assert self.now(mode, buf, len(buf)) == len(buf.value) and not self.open
        return buf.value


def test_bluetooth_shows_no_rate(fw):
    pcm = Pcm(fw)
    assert pcm.text() == b'44.1k'
    pcm.way = USB
    assert pcm.text() == b'44.1k'
    pcm.way = BLUETOOTH  # the PCM still open underneath: a USB DAC's display shows only what comes over its cable
    assert pcm.text() == b''
    pcm.way = HEADPHONE
    assert pcm.text() == b'44.1k' and pcm.text(mode=0) == b''  # and none with Show Sample Rate off


@pytest.mark.parametrize('rate, name, text', [
    (176400, b'x.dsf', b'DSD64'), (176400, b'x.DFF', b'DSD64'), (176400, b'x.ISO', b'DSD64'),  # in any case
    (176400, b'x.Dsf', b'DSD64'),
    (176400, b'x.flac.dsf', b'DSD64'),      # the last extension is the file's
    (352800, b'x.dsf', b'DSD128'),          # 16 DSD bits a frame: the rate over 44,100, times 16
    (88200, b'x.dsf', b'88.2k'),            # under 176.4 kHz no PCM carries DoP: the player made PCM of it
    (176400, b'x.flac', b'176.4k'), (176400, b'x.dsf.flac', b'176.4k'), (176400, b'x.dsfx', b'176.4k'),
    (176400, b'dsf', b'176.4k')])           # a name with no extension
def test_a_dsd_song_on_a_fast_pcm_reads_as_dsd(fw, mcl, records, rate, name, text):
    """DoP (docs/internals.md, Sample rate in the status bar): the playing song's file decides, not the PCM's format,
    which is the same 32-bit PCM for a FLAC at that rate."""
    pcm, pcm_text = Pcm(fw, rate), b'%sk' % str(rate / 1000).encode()
    Queue(fw, mcl, [records.song(b'/mnt/mmc/A/a.flac'), records.song(b'/mnt/mmc/A/' + name)], pos=1)
    assert pcm.text() == text
    mcl.pos = 0  # the FLAC before it plays
    assert pcm.text() == pcm_text
    mcl.pos = 2  # past the queue's end: no song
    assert pcm.text() == pcm_text


def test_dop_uses_the_active_output_and_ignores_a_stopped_queue(fw, mcl, records):
    pcm = Pcm(fw, 705600)
    Queue(fw, mcl, [records.song(b'/mnt/mmc/a.dsf')], pos=0)
    assert pcm.text() == b'705.6k'
    pcm.way = USB
    assert pcm.text() == b'DSD256'
    fw.mock('mclGetPlayStatus', lambda *_: 1)
    assert pcm.text() == b'705.6k'


def test_no_queue_is_no_dsd_song(fw, mcl):
    assert Pcm(fw, 352800).text() == b'352.8k'


def test_the_ticks_read_says_when_the_text_changes(fw):
    """bar_rate_stale: 1 only when the text differs from the last read's, so the bar repaints then and not each
    second."""
    pcm, stale = Pcm(fw), fw.fn('bar_rate_stale', C.c_int)
    setting = fw.var('sr_setting', C.c_int)
    # pod_value reads the config on its first call, so the setting is written after it
    assert stale() == 0  # Show Sample Rate off: no text, as before
    setting.value = 1
    assert (stale(), stale()) == (1, 0)
    pcm.rate = 96000
    assert (stale(), stale()) == (1, 0)
    pcm.way = BLUETOOTH
    assert (stale(), stale()) == (1, 0)  # the text goes: one repaint takes it off the bar
    pcm.way = HEADPHONE
    assert (stale(), stale()) == (1, 0)
    setting.value = 0
    assert (stale(), stale()) == (1, 0)  # switched off: the text goes the same way
    assert not pcm.open  # the tick's reads close their files too


class Pcms(Pcm):
    """Several PCMs open at once, {(card, device): (rate, format, state)}."""
    def __init__(self, fw, pcms):
        super().__init__(fw)
        self.pcms = pcms

    def files(self):
        return {path: text for at, pcm in self.pcms.items() for path, text in pcm_files(*at, *pcm).items()}


def rate_bar(fw, st, ui, used=20, title=False):
    """The bar as bar_sync leaves it for the rate's paint: its slot found (and Classic's title), the right-hand group's
    ink reaching used px left of the slot's right end, at x 340."""
    bar = Bar(fw, ui, title=title)
    st.bar_slot, st.bar_title = bar.slot, bar.title
    fw.fn('bar_rate_room', None, C.c_int)(used)
    return bar


def tick_and_paint(fw, bar):
    """The tick's read of the rate, then the bar's paint of it: the (text, x) it draws."""
    fw.fn('bar_rate_stale', C.c_int)()
    canvas = Canvas(fw)
    fw.fn('bar_rate_paint', None, C.c_void_p, C.c_void_p)(bar.bar, canvas.p)
    return [(text, rect[0]) for text, rect, *_ in canvas.texts]


@pytest.mark.parametrize('way, rate, fmt, status, text', [
    (USB, 1411200, b'S32_LE', 2, 'DSD512'),
    (USB, 88200, b'S32_LE', 2, '88.2k'),          # a rate USB carries no DoP at
    (HEADPHONE, 176400, b'U32_LE', 2, 'DSD64'),   # an unsigned format's bits count as a signed one's
    (HEADPHONE, 176400, b'SPECIAL', 2, '176.4k'),  # no width in the name: not known to hold DoP
    (HEADPHONE, 176400, b'S32_LE', 3, 'DSD64')])  # paused
def test_the_bar_shows_dsd_where_the_pcm_can_carry_a_dsd_song(fw, st, ui, mcl, records, way, rate, fmt, status, text):
    theme(fw, st, SAMPLERATE=1, TIMETITLE=1)
    bar, pcm = rate_bar(fw, st, ui), Pcm(fw, rate, fmt)
    pcm.way = way
    fw.mock('mclGetPlayStatus', lambda *_: status)
    Queue(fw, mcl, [records.song(b'/mnt/mmc/a.dsf')])
    assert tick_and_paint(fw, bar) == [(text, STATUS_GAP)]


def test_a_card_apps_source_over_a_queued_dsd_song_shows_the_pcms_own_rate(fw, st, ui, mcl, records):
    theme(fw, st, SAMPLERATE=1, TIMETITLE=1)
    bar, _ = rate_bar(fw, st, ui), Pcm(fw, 176400)
    Queue(fw, mcl, [records.song(b'/mnt/mmc/a.dsf')])
    assert tick_and_paint(fw, bar) == [('DSD64', STATUS_GAP)]
    source(fw)  # stock's player still says it plays
    assert tick_and_paint(fw, bar) == [('176.4k', STATUS_GAP)]


def test_of_several_open_pcms_the_bar_shows_the_running_one_else_the_first(fw, st, ui):
    theme(fw, st, SAMPLERATE=1, TIMETITLE=1)
    bar, stale = rate_bar(fw, st, ui), fw.fn('bar_rate_stale', C.c_int)
    headphones, usb = (0, 0), (1, 0)
    pcm = Pcms(fw, {headphones: (44100, b'S32_LE', b'PREPARED'), usb: (96000, b'S32_LE', b'PREPARED')})
    assert stale() and tick_and_paint(fw, bar) == [('44.1k', STATUS_GAP)]  # neither runs
    pcm.pcms[usb] = (96000, b'S32_LE', b'RUNNING')
    assert stale() and tick_and_paint(fw, bar) == [('96k', STATUS_GAP)]
    pcm.pcms = {headphones: (44100, b'S32_LE', b'RUNNING'), usb: (96000, b'S32_LE', b'PREPARED')}
    assert stale() and tick_and_paint(fw, bar) == [('44.1k', STATUS_GAP)]
    pcm.pcms = {(0, 0): (44100, b'S32_LE', b'PREPARED'), (0, 1): (96000, b'S32_LE', b'RUNNING')}  # one card's two
    assert stale() and tick_and_paint(fw, bar) == [('96k', STATUS_GAP)]
    assert not pcm.open


def test_the_24_hour_clocks_narrower_room_lets_the_rate_go_before_it(fw, st, ui):
    theme(fw, st, SAMPLERATE=1, TIMETITLE=1)
    bar, _ = rate_bar(fw, st, ui), Pcm(fw)
    st.bar_state = ui.widget(bar.bar, 'play', 0, 0, 100, 30)
    assert tick_and_paint(fw, bar) == [('44.1k', 320 - STATUS_GAP - 47)]  # 12:59 PM starts too soon for it
    fw.var('g_time24h_flag', C.c_ubyte).value = 1
    assert tick_and_paint(fw, bar) == [('44.1k', 100 + STATUS_GAP)]


@pytest.mark.parametrize('t', [MINIMAL, MODERN])
@pytest.mark.parametrize('timetitle', [0, 2])  # Time in Title: Off, Only on Home
def test_a_pages_title_keeps_all_of_the_clocks_box_from_the_rate(fw, st, ui, t, timetitle):
    theme(fw, st, t, SAMPLERATE=1, TIMETITLE=timetitle)
    fw.var('g_time24h_flag', C.c_ubyte).value = 1
    bar, _ = rate_bar(fw, st, ui), Pcm(fw)
    st.bar_state = ui.widget(bar.bar, 'play', 0, 0, 100, 30)
    if not timetitle:  # Only on Home has the clock after the icons until a page's title takes its box
        assert tick_and_paint(fw, bar) == [('44.1k', 100 + STATUS_GAP)]
    bar_title(fw, bar, window(ui, 'display_page', 'Display'))
    assert st.bar_titled == 1
    assert tick_and_paint(fw, bar) == [('44.1k', 320 - STATUS_GAP - 47)]


def test_classics_rate_goes_by_the_icons_once_the_clock_makes_way_for_the_title(fw, st, ui):
    theme(fw, st, CLASSIC, SAMPLERATE=1, TIMETITLE=0)
    bar, _ = rate_bar(fw, st, ui, used=100, title=True), Pcm(fw, 96000)
    st.bar_eq = bar.eq
    ui.set_text(bar.title, 'Mix')
    assert tick_and_paint(fw, bar) == [('96k', 20 + 2 + 28 + STATUS_GAP)]  # between the title's ink and the clock
    bar_title(fw, bar, 0)
    assert st.bar_titled == 1
    assert tick_and_paint(fw, bar) == [('96k', 340 - 100 - STATUS_GAP - 28)]


@pytest.mark.parametrize('timetitle, x', [
    (1, 20 + STATUS_GAP),               # nothing before it: where the title starts
    (2, 340 - 100 - STATUS_GAP - 28)])  # Only on Home's clock is there
def test_classics_rate_beside_an_empty_title(fw, st, ui, timetitle, x):
    theme(fw, st, CLASSIC, SAMPLERATE=1, TIMETITLE=timetitle)
    bar, _ = rate_bar(fw, st, ui, used=100, title=True), Pcm(fw, 96000)
    assert tick_and_paint(fw, bar) == [('96k', x)]


def test_classics_rate_takes_a_hidden_title_for_none(fw, st, ui):
    theme(fw, st, CLASSIC, SAMPLERATE=1, TIMETITLE=1)
    bar, _ = rate_bar(fw, st, ui, used=100, title=True), Pcm(fw, 96000)
    ui.set_text(bar.title, 'Mix')
    ui.shown[bar.title] = 0
    assert tick_and_paint(fw, bar) == [('96k', 20 + STATUS_GAP)]
    ui.shown[bar.title] = 1
    assert tick_and_paint(fw, bar) == [('96k', 20 + 2 + 28 + STATUS_GAP)]
