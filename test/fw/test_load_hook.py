"""What stock's page loader and click dispatch pass on (ringnav_ui_load, ringnav_dispatch): the keyboard's held space
whatever the theme, Korean syllables, and Search, T9 and the playlist's box laid out in Classic alone."""
import ctypes as C
import struct

import pytest

from conftest import O, st  # noqa: F401 (st: a fixture)
from test_hangul import Keyboard
from test_nav_paint import CLASSIC, MINIMAL, MODERN, named, playlist_box, search_window, theme, ui_load, world  # noqa: F401

STOP = 11


@pytest.mark.parametrize('look', [MINIMAL, CLASSIC, MODERN])
def test_a_keyboard_loaded_slides_the_cursor_by_its_held_space(fw, st, look):  # noqa: F811
    k = Keyboard(fw)
    theme(fw, look)
    k.kb = k.ui.window('kb_default_t9', (0, 60, 375, 260), 'keyboard')
    panel = k.ui.add('pages', k.kb, (0, 0, 375, 260), 'panel')
    k.spaces = [k.ui.add('button', k.ui.add('view', k.ui.add('view', panel, (0, 0, 375, 260), 'lower')), (203, 166, 120, 50), 'space')]
    ui_load(fw, st, b'kb_default_t9', k.kb.addr)
    k.down()
    k.wait(500)
    assert k.move(230) == [STOP] and k.cursor == 7


def test_korean_keys_touched_build_one_syllable(fw):
    k = Keyboard(fw, text='Mix ', cursor=4)
    ui, row = k.ui, k.spaces[0].parent
    row.parent.name = 'lower_ko'
    fw.fn('kb_cursor', None, C.c_void_p)(k.kb.addr)
    k.selected = (4, 4)

    def commit(im, text, *_):
        (a, b), letters = k.selected, C.string_at(text).decode()
        ui.set_text(k.box, ui.text(k.box)[:a] + letters + ui.text(k.box)[b:])
        k.cursor = a + len(letters)
        k.selected = (k.cursor, k.cursor)
        return 0
    fw.mock('input_method_commit_text', commit)
    dispatch = fw.fn('ringnav_dispatch', C.c_int, C.c_void_p, C.c_void_p)
    for letter in 'ㅎㅏㄴ':
        key, event = ui.add('button', row, name=letter), C.create_string_buffer(64)
        ui.set_text(key, letter)
        struct.pack_into('<i', event, O['EVENT_TYPE'], O['EVT_CLICK'])
        assert dispatch(key.addr, C.addressof(event)) == STOP
    assert ui.text(k.box) == 'Mix 한' and not fw.calls('stock_dispatch_trampoline')


@pytest.mark.parametrize('look', [CLASSIC, MODERN])
def test_search_t9_and_the_playlists_box_take_classics_layout_in_classic_alone(fw, world, st, look):  # noqa: F811
    theme(fw, look)
    classic, held = look == CLASSIC, lambda name: st(name, C.c_void_p).value
    win = search_window(world)
    navbar, tabs = world[named(world, win, 'view_navbar')], named(world, win, 'tab_control')
    stock = world.at(tabs)
    ui_load(fw, st, b'search_dialog', win)
    assert (held('search_win') == win, not navbar.visible, world.at(tabs) != stock) == (classic,) * 3
    kb = world.window('kb_default_t9', box=(0, 60, 375, 260), top=False)
    ui_load(fw, st, b'kb_default_t9', kb)
    assert held('kb_win') == (kb if classic else None)
    box = playlist_box(world)
    ui_load(fw, st, b'addplaylist_dialog', box)
    assert held('pl_box') == (box if classic else None)
