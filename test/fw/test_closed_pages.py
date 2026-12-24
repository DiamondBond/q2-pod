"""A page that has closed is forgotten: once AWTK has destroyed its window, no variable of the payload's still points into
it. One that did would have the next poll, theme or key press write a freed widget, or another page's in its place."""
import ctypes as C
import struct

import pytest

import test_nav_library_pages as library
import test_nav_painters as painters
import test_nav_playing as playing
from conftest import O, Config, mcl  # noqa: F401
from test_headset import BATTERY, Player, flags, hs, mode_packet, parse, poll
from test_nav_display_library import Display, Settings, Ui, button_of, free
from test_nav_playing import st as state  # noqa: F401

ONLY_COMPARED = {'theme_view'}  # the last list of choices: never followed, only compared with a list on screen


def pointing(fw, blocks):
    """The payload's variables, each with the offset in it, that hold an address inside blocks, [(address, size)]."""
    low, high = min(blocks)[0], max(a + n for a, n in blocks)
    found = []
    for name, size in fw.sizes.items():
        # fw_: the harness's and stock's; without an export, a function's own static
        if name.startswith('fw_') or name in ONLY_COMPARED or not hasattr(fw.lib, name):
            continue
        raw = C.string_at(C.addressof(C.c_char.in_dll(fw.lib, name)), size)
        for half in (0, 4):  # a pointer can start on either half of 8 bytes
            count = max(size - half, 0) // 8
            found += [f'{name}+{half + 8 * i}' for i, value in enumerate(struct.unpack_from(f'<{count}Q', raw, half * bool(count)))
                      if low <= value < high and any(a <= value < a + n for a, n in blocks)]
    return found


@pytest.mark.parametrize('look', [0, 1])  # Minimal, Classic
@pytest.mark.parametrize('path, held', [
    ('Controls', 1), ('Appearance', 1), ('Appearance/Theme', 0), ('Appearance/Light Mode', 1), ('Appearance/Accent', 0),
    ('Appearance/Accent/Custom', 1), ('Appearance/Home Screen', 1), ('Appearance/Home Screen/Shortcut', 0),
    ('Appearance/Home Screen/Pinned App', 0), ('Appearance/Status Bar', 1), ('Appearance/Now Playing', 1)])
def test_a_settings_page_that_closed_is_forgotten(fw, path, held, look):
    Config(fw, THEME=look)
    ui = Ui(fw)
    system, page = Settings(fw, ui), Display(fw, ui)
    view = system.view
    for name in path.split('/'):
        ui.click(button_of(view, name))
        view = page.view()

    def walk(w):
        return [w, *(x for c in w.children for x in walk(c))]
    win = page.pages[-1]
    blocks = [(w.addr, 0x78) for w in walk(win)]
    assert bool(pointing(fw, blocks)) == held  # what it kept while open
    ui.wm.children.remove(win)
    free(ui, win)
    assert pointing(fw, blocks) == []


def test_bluetooth_options_and_listening_mode_that_closed_are_forgotten(fw):
    """With AirPods on, whose reports write both pages, and the Headset Button Test running, which writes its row."""
    ui, win, view, settings, build = painters.settings_page(fw, painters.MINIMAL, 'bluetooth_page', 'scroll_view_bluetooth', 7)
    fw.mock('stock_btrows_trampoline', build)
    flags(fw)
    player, state = Player(fw), hs(fw)
    state.running = state.linked = state.airpods = 1
    view = painters.bluetooth_options(fw, ui, win, view)
    options = ui.top
    parse(fw, BATTERY), parse(fw, mode_packet(2))
    poll(fw, player)
    painters.click(ui, painters.row(ui, view, 'Headset Button Test'))
    listening = ui.window('display_page')
    ui.add('scroll_view', listening, name='scroll_view_display')
    fw.mock('navigator_to', lambda *_: fw.fn('ringnav_display', C.c_int, C.c_void_p, C.c_void_p)(listening.addr, None))
    painters.click(ui, view.children[0])
    for page, kept in ((listening, 1), (options, 2)):
        blocks = [(w.addr, 0x200) for w in page.walk()]
        assert len(pointing(fw, blocks)) >= kept
        painters.free(ui, page)
        assert pointing(fw, blocks) == []


def destroyed(ui, w):
    """w and all it holds destroyed: test_nav_playing's widgets, their blocks."""
    blocks = [(w, 0x400)] + [b for k in ui.kids.get(w, ()) for b in destroyed(ui, k)]
    ui.emit(w, O['EVT_DESTROY'], 0)
    return blocks


@pytest.fixture
def world(fw):
    return playing.Ui(fw)


@pytest.mark.parametrize('look', ['MINIMAL', 'CLASSIC', 'MODERN', 'COMPACT'])
@pytest.mark.parametrize('centred', [0, 1])
def test_now_playing_that_closed_is_forgotten(fw, world, mcl, state, look, centred):  # noqa: F811
    playing.theme(fw, state, getattr(playing, look), NPCENTRED=centred)
    now = playing.Lyrics(fw, world, mcl, state, sec=35)
    now.poll(1)
    playing.tap(world, now.lyric, O['EVT_POINTER_DOWN'], 100, 100)
    playing.tap(world, now.lyric, O['EVT_POINTER_UP_BEFORE'], 100, 100)  # its lyrics over the whole page
    assert state.np_full and state.np_win == now.win and state.np_cover == now.cover
    blocks = destroyed(world, now.win)
    assert pointing(fw, blocks) == [] and not state.np_full


@pytest.mark.parametrize('name', ['shuffle_menu', 'most_played', 'long_songs', 'ratings_menu'])
def test_a_library_page_that_closed_is_forgotten(fw, name):
    Config(fw)
    ui = library.Ui(fw)
    library.call(fw, name)
    win = ui.top()
    blocks = [(w, 0x200) for w in (win, *ui.subtree(win))]
    assert pointing(fw, blocks)
    ui.close(win)
    assert pointing(fw, blocks) == []


def test_long_songs_left_while_it_measures_frees_no_list_a_held_ratings_row_played(fw, mcl, state):  # noqa: F811
    """Its page's close frees the songs its rows play, none yet; the shuffle's list was the hold's own, gone by then."""
    ui, songs = library.Ui(fw), library.Songs()
    rated = library.Rated(fw, ui, songs)
    library.call(fw, 'ratings_menu')
    fw.fn('ratings__rt_shuffle', C.c_int, C.c_void_p)(None)  # Top Rated held

    def freed():
        return [a[0] for _, a in fw.calls('fw_deque_destroy')]
    (queue, *_), = ui.played
    held = freed()[-1]
    assert sorted(queue) == sorted([rated.fav, rated.four]) and state.rt_list != held
    library.Probe(fw, {b'/m/fav.flac': 700})
    library.call(fw, 'long_songs')
    ui.close(ui.top())  # Measuring songs
    assert freed().count(held) == 1
