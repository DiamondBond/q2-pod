"""What the status bar's own paint and one-second tick bring up to date: Show Sample Rate's text (docs/internals.md#sample-rate)
and Home's Now Playing row."""
import ctypes as C

import pytest

from conftest import Deques, mcl  # noqa: F401 (mcl: a fixture)
from test_bar_rate import Pcm
from test_coverflow import now_playing_home
from test_nav_display_library import Ui as Pages, appearance, button_of, readings
from test_nav_playing import Bar, st, theme, ui  # noqa: F401 (st and ui: fixtures)


def test_show_sample_rate_follows_a_new_rate_at_the_bars_next_tick(fw, st, ui):  # noqa: F811
    theme(fw, st, SAMPLERATE=1)
    bar, pcm, lit, redrawn = Bar(fw, ui), Pcm(fw), fw.var('g_backlight_status', C.c_ubyte), []
    fw.mock('widget_invalidate_force', lambda w, *_: redrawn.append(w))
    showface = fw.fn('ringnav_showface', C.c_int, C.c_void_p)

    def tick():
        redrawn.clear()
        showface(bar.bar)
        return redrawn == [bar.bar]
    lit.value = 1
    tick()
    assert not tick()  # the same rate
    pcm.rate = 96000
    assert tick() and not tick()
    lit.value, pcm.rate = 0, 192000
    fw.var('fw_log_n', C.c_int).value = 0
    assert not tick() and not [a for _, a in fw.calls('fw_open') if b'asound' in C.string_at(a[0])]  # dark: not even read
    lit.value = 1
    assert tick()


def test_show_sample_rate_shows_as_its_row_is_switched_on(fw):
    ui = Pages(fw)
    page = appearance(fw, ui)
    Pcm(fw)
    bar = ui.add('view').addr
    fw.var('fw_ctx_system_bar', C.c_void_p).value = bar
    ui.click(button_of(page.view(), 'Status Bar'))
    fw.var('fw_log_n', C.c_int).value = 0
    ui.click(button_of(page.view(), 'Show Sample Rate'))
    assert readings(page.view())['Show Sample Rate'] == 'On'
    assert bar in [a[0] for _, a in fw.calls('widget_invalidate_force')]
    assert fw.fn('bar_rate_stale', C.c_int)() == 0  # read then, not a second later


@pytest.mark.parametrize('front', ['Home', 'a page over it'])
def test_homes_now_playing_row_follows_the_queue_as_the_bar_paints(fw, mcl, front):  # noqa: F811
    ui, h = now_playing_home(fw, 0)
    h.open(fw)
    row, queue = h.rows['img_playing'], fw.var('fw_ctx_mcl_pdeqplaylist', C.c_void_p)
    bar = ui.make(0, 'system_bar', 0, 0, 375, 30)
    for name, kind in (('img_bt', 'image'), ('img_wifi', 'image'), ('label_battery', 'label'), ('view_battery', 'view'),
                       ('img_battery', 'image')):
        ui.make(bar, kind, 0, 0, 20, 30, name=name)
    if front != 'Home':
        ui.top = ui.make(0, 'window', 0, 30, 375, 290, name='album_page')
    sync = fw.fn('bar_sync', None, C.c_void_p)
    for songs in ([1], [], [1]):
        queue.value = Deques(fw).new(songs) if songs else 0
        sync(bar)
        assert (ui[h.view].kids.index(row) == 0, ui[row].visible) == (bool(songs), bool(songs))
