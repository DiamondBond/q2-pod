"""Now Playing under another one (a song started from a page opened over it): back in front, the first page goes on as it was
left, on whichever of its pages (docs/internals.md, Now Playing)."""
import ctypes as C

import pytest

from conftest import O, Config
from test_nav_playing import MODERN, Now, st, theme, ui  # noqa: F401 (st, ui: fixtures)


@pytest.fixture
def pages(fw, ui, mcl, st):  # noqa: F811
    """A Now Playing with Centred's icons, and another opened over it."""
    theme(fw, st, MODERN, NPCENTRED=1)
    fw.mock('list_item_create', lambda p, x, y, w, h, *_: ui.widget(p, '', x, y, w, h))
    page = Now(fw, ui, mcl, st, opened=False)
    icons = ui.widget(page.win, 'view_buttons', 0, 0, 375, 225)
    assert page.open() == 41
    return page, icons, lambda: Now(fw, ui, mcl, st)


def turn(ui, page, to):  # noqa: F811
    ui.ints[page.slide, b'value'] = to
    ui.emit(page.slide, O['EVT_VALUE_CHANGED'])


@pytest.mark.parametrize('left_on, shown', [(0, 1), (1, 0)], ids=['the art', 'the lyrics'])
def test_centred_s_icons_come_back_with_the_page_they_belong_to(ui, pages, left_on, shown):  # noqa: F811
    page, icons, open_another = pages
    turn(ui, page, left_on)
    handlers = [h for h in ui.handlers if h[0] in (page.win, page.slide)]
    other = open_another()
    page.front()
    ui.emit(other.win, O['EVT_DESTROY'])
    assert ui.shown.get(icons, 1) == shown and bool(ui.due('icons_fade')) == shown
    assert [h for h in ui.handlers if h[0] in (page.win, page.slide)] == handlers  # each still once


def test_the_halo_s_art_is_found_again_on_the_page_that_had_it(ui, pages, fw):  # noqa: F811
    """The visualizer's Halo has the cover in its middle: on the page come back to, that cover shows as before."""
    page, _, open_another = pages
    Config(fw, VIS=3)
    ui.set_str(page.cover, b'image', b'file:///tmp/coverpic.jpg')
    fw.mock('image_base_set_image', lambda w, src, *_: ui.set_str(w, b'image', C.string_at(src)))
    other = open_another()
    page.front()
    ui.emit(other.win, O['EVT_DESTROY'])
    turn(ui, page, len(ui.kids[page.slide]) - 1)
    tick, = ui.due('visualizer__tick')
    ui.run(tick)
    art = ui.lookup(page.win, 'vis_art', 0)
    assert ui.shown[art] == 1 and ui.prop(art, b'image') == b'file:///tmp/coverpic.jpg'
