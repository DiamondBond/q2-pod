"""Now Playing as the song changes, or a second scrub starts, while the last one's marquee, press or seek is still under
way (docs/internals.md#now-playing), and the shuffle's count on the lock screen."""
import ctypes as C
from types import SimpleNamespace

import pytest

from conftest import O, mcl  # noqa: F401
from test_lock_glance import Glance, now as clock, tick  # noqa: F401 (clock: a fixture)
from test_nav_lists import Canvas
from test_nav_painters import rows_rebuilt
from test_nav_playing import CLASSIC, KEY_NEXT, LINES, MINIMAL, SLOT, Lyrics, Now, press, scrub, st, tap, tap_line, theme, ui  # noqa: F401


def plays(fw, now, at, album):
    """The queue's song at plays, its file's album tag read, and the page brought up to date."""
    info = C.addressof(fw.var('fw_ctx_g_play_id3_info', C.c_char * 2716))
    C.memmove(info, now.paths[at].raw, len(now.paths[at].raw))
    C.memmove(info + O['ID3_ALBUM'], album + b'\0', len(album) + 1)
    now.mcl.pos = at
    fw.fn('np_sync', C.c_int, C.c_void_p)(now.win)


@pytest.mark.parametrize('album', [b'Blue', b'The Complete Village Vanguard Recordings'])
def test_the_next_songs_album_starts_at_its_first_letter_whatever_the_last_had_scrolled(fw, ui, mcl, st, album):  # noqa: F811
    theme(fw, st, MINIMAL)
    now, canvas = Now(fw, ui, mcl, st), Canvas(fw)

    def painted():
        canvas.texts.clear()
        fw.fn('navigation__paint_caps', None, C.c_void_p, C.c_void_p)(now.win, canvas.at)
        return canvas.texts[0][:2]
    plays(fw, now, 3, b'A Night at the Village Vanguard')
    letter, x = painted()
    for _ in range(12):
        ui.run(ui.due('np_marquee')[0])
    assert letter == 'A' and painted()[1] < x and st.np_off > 0
    plays(fw, now, 4, album)
    assert ui.due('np_marquee') == [] and painted() == (album[:1].decode(), x)
    waits = [ui.timers[t][2] for t in ui.due('np_marquee')]
    assert waits == ([O['MARQUEE_HOLD_MS']] if len(album) > 10 else [])  # held at its start, as any album's


def test_a_second_paused_scrub_left_with_return_keeps_its_own_target(fw, ui, mcl, st):  # noqa: F811
    theme(fw, st, CLASSIC)
    now = Now(fw, ui, mcl, st, status=3)
    scrub(now)
    ui.now += 300
    now.key(KEY_NEXT)
    press(now, ui.now + 1000)  # the first seek: paused, it waits for Play
    first = now.value()
    assert len(ui.due('settle_poll')) == 1
    scrub(now, ui.now + 1000)
    for _ in range(2):
        ui.now += 300
        now.key(KEY_NEXT)
    to = now.value()
    assert to > first
    fw.fn('np_cancel', None)()  # Return
    assert [s[1] for s in now.seeks()] == [first, to] and now.value() == to
    assert len(ui.due('settle_poll')) == 1 and fw.calls('playing_timer_start') == []


def test_a_finger_down_on_a_line_as_the_song_changes_seeks_nowhere_in_the_new_one(fw, ui, mcl, st):  # noqa: F811
    theme(fw, st, CLASSIC)
    lyr = Lyrics(fw, ui, mcl, st)
    line = SLOT + SLOT // 2
    tap_line(ui, lyr, line)  # full screen, where a tap on a line seeks
    at = ui.screen(lyr.lrc)[1] + line
    tap(ui, lyr.lyric, O['EVT_POINTER_DOWN'], 100, at)
    mcl.pos += 1
    for row, (text, _) in zip(lyr.rows, LINES):  # stock puts the new song's lines up under the finger
        ui.set_text(row, text)
    rows_rebuilt(fw, SimpleNamespace(addr=lyr.win))
    tap(ui, lyr.lyric, O['EVT_POINTER_UP_BEFORE'], 100, at)
    assert lyr.seeks() == [] and st.np_full
    tap_line(ui, lyr, line)
    assert lyr.seeks() == [0]  # a tap of its own does


def test_the_lock_screens_count_under_the_shuffle_button_is_the_songs_heard(fw, mcl, clock):  # noqa: F811
    mcl.mode, mcl.type = 2, 0xf001
    g = Glance(fw, mcl, queue=3, pos=1)
    assert g.text('count') == '1 of 3'
    mcl.pos = 0
    tick(fw)
    assert g.text('count') == '2 of 3'
    mcl.mode = 3  # Shuffle off: its place in the queue
    tick(fw)
    assert g.text('count') == '1 of 3'
