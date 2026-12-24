"""Home's pane as what it shows changes (docs/internals.md#home): the Shortcut's Sleep Timer and a card app's pane.png put on
the card since; and a compilation's album in Cover Flow's letters and in Go to Album."""
import ctypes as C

import pytest

from conftest import Deques
from test_coverflow import (CLASSIC, CLASSIC_MODERN, HOME_PW, PANE, PANE_SERVICE, SORT_ARTIST, Albums,
                            Bitmaps, Canvas, Files, Rec, app_rig, cf, home_open, home_row, png_head, rgba)
PANE_SLEEP = PANE_SERVICE + 1  # coverflow_home.c's enum
ALBUM_TRACKS = 3  # coverflow.h's cf.scoped: one album's page
MINUTE = 60000


@pytest.mark.parametrize('theme, gear', [(CLASSIC, 'classic_light_icon_gear'), (CLASSIC_MODERN, 'flat_pane_icon_gear')])
def test_a_sleep_timer_shortcut_shows_the_gear_with_no_caption(fw, theme, gear):
    _, ui, h, home = home_open(fw, theme, SHORTCUT='13')
    assert home_row(fw, h.view, h.rows['img_rockbox']) == PANE_SLEEP
    bitmaps = Bitmaps(fw, {gear: (96, 96, rgba(1, 1, lambda x, y: (0, 0, 0, 0)))})
    canvas = Canvas(fw)
    fw.fn('home_pane_paint', None, C.c_void_p, C.c_int, C.c_int, C.c_int, C.c_int)(canvas.p, 0, 0, HOME_PW, 294)
    assert bitmaps.loads == [gear] and len(canvas.images) == 1 and not canvas.texts


def test_an_apps_pane_png_put_on_the_card_since_shows_once_home_is_back_after_a_minute(fw):
    """docs/librespot.md: read when the row is first shown, and again once Home comes back a minute or more later."""
    _, home, bitmaps, canvas, paint = app_rig(fw, files=False)
    now = [100000]
    fw.mock('time_now_ms', lambda *_: now[0])
    fw.mock('fw_pthread_create', lambda *_: 11)  # the counts' thread, not this test's
    back = fw.fn('coverflow_home__home_counts', C.c_int, C.c_void_p)
    back(None)
    paint()
    bitmaps.loads.clear()
    paint()
    assert bitmaps.loads == ['classic_light_icon_game']
    Files(fw, {PANE[7:]: png_head(10, 6)})
    for later, shown in (MINUTE // 2, False), (MINUTE + 1, True):
        now[0] = 100000 + later
        back(None)
        bitmaps.loads.clear()
        paint()
        assert (PANE in bitmaps.loads) == shown, later


def test_by_album_artist_the_letters_are_the_album_artists(fw):
    """Artists set to Album Artist: the covers' order, so a turn's letter and its stops, go by it, whoever sings the first
    song of a compilation."""
    fw.var('fw_ctx_artist_type', C.c_int).value = 1
    names = [('Abba', 'Abba'), ('Various', 'Queen'), ('Various', 'Beck'), ('Zappa', 'Zappa')]
    covers = Albums(fw, artists=[n for n, _ in names], sort=SORT_ARTIST)
    covers.recs = [Rec(artist=sings, album_artist=owner) for owner, sings in names]
    assert [chr(covers.g.initial(i)) for i in range(4)] == ['A', 'V', 'V', 'Z']
    assert covers.jump(0, 1) == (1, ord('V')) and covers.jump(1, 1) == (2, ord('Z'))  # past both of Various's


@pytest.mark.parametrize('song, shown', [
    (dict(album='Comp', artist='Beck', path='/m/C/2.flac'), 1),  # the page's own album, another of its singers
    (dict(album='Comp', artist='Queen', path='/m/D/1.flac'), 0),  # its namesake in another folder
    (dict(album='Other', artist='Queen', path='/m/C/3.flac'), 0)])
def test_go_to_album_has_nowhere_to_go_only_from_the_page_of_that_album(fw, song, shown):
    page = Rec(album='Comp', artist='Queen', path='/m/C/1.flac')
    q = Deques(fw)
    c = cf(fw)
    c.page, c.scoped, c.albums = 0x77, ALBUM_TRACKS, q.new([page.p])
    assert fw.fn('coverflow_shows_album', C.c_int, C.c_void_p)(Rec(**song).p) == shown
