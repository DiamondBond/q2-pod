"""Rows and fields that keep to their own list: Recently Added's Albums beside Albums, more rated artists than the
wheel's 512 collected rows, and Set Time's hour after a swipe."""
import ctypes as C

from conftest import O
from test_nav_library_pages import ArtistDb, Files, call, rate_artists
from test_nav_library_pages import ui as pages  # noqa: F401
from test_nav_lists import Page, chosen, paint, titles, ui  # noqa: F401
from test_nav_loop import KEY_NEXT, Ui, classic, index, keys, open_time, stock_bytes  # noqa: F401


def test_recently_addeds_albums_and_albums_each_remember_their_own_row(fw, ui):  # noqa: F811
    """One page and one class for both; Recently Added's is by date (albums_by_date)."""
    fw.var('fw_ctx_g_class_type', C.c_int).value = O['CLASS_ALBUMS']
    by_date = fw.var('albums_by_date', C.c_int)

    def opened(recent):
        by_date.value = recent
        page = Page(ui, titles(40), name='album_page')
        paint(fw, page)
        return page
    chosen(fw, ui, opened(0), 25)
    recent = opened(1)
    assert recent.selected == 0  # its newest album
    chosen(fw, ui, recent, 8)
    assert [opened(r).selected for r in (0, 1, 0)] == [25, 8, 25]


def test_the_wheel_reaches_every_rated_artist_past_row_512(fw, pages):  # noqa: F811
    """A page of more than ROWS_MAX rows gives the wheel their pitch, for it to go by; the rows it collects end at 512."""
    Files(fw)
    db = ArtistDb(fw)
    names = [b'Artist %03d' % i for i in range(520)]
    db.lib.executemany('insert into songtable(id, fileurl, songer, albumsonger) values (?, ?, ?, ?)',
                       [(100 + i, f'/m/a{i}.flac', name.decode(), '') for i, name in enumerate(names)])
    rate_artists(fw, *((name, 3) for name in names))
    call(fw, 'rated_artists')
    page = pages.top()
    view, rows = pages.view(page), pages.rows(page)
    assert [name for name, _ in rows] == [name.decode() for name in names]
    assert pages.props[view, '_ringnav_pitch'] * len(names) == pages.props[view, 'virtual_h']


def test_after_a_swipe_to_the_time_the_wheel_turns_the_hour_and_no_hidden_month(fw, keys, classic):  # noqa: F811
    """A 12-hour clock's page has six fields, its AM or PM the last."""
    top, _ = open_time(fw, Ui(fw), at=(4, 2, 4, 21, 5))
    top.ints[b'_edit_field'] = 1  # the month
    top.find(b'slide_view').ints[b'value'] = 1  # swiped to the time
    keys(KEY_NEXT)
    assert (index(top, 'tselector_hour'), index(top, 'tselector_month')) == (22, 2)
