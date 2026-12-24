"""What the Play/Pause hold's menu does next: a hold after a list left with Return, the pages Go to opens, and a second
pick or key while the Playlists picker and the editor's search are still at work (docs/internals.md#queue-menu)."""
import ctypes as C

import pytest

import test_nav_display_library as albums
import test_nav_hold as held
from conftest import O, mcl  # noqa: F401
from test_addon import Ap
from test_nav_display_library import records  # noqa: F401
from test_nav_hold import (CLASSIC, EVT_CLICK, EVT_IM_ACTION, KEY_RETURN, MINIMAL, PLAYING_ROWS, PLAYLIST_PICK, REC_PATH,
                           SLICE_MS, Mn, advanced, editor, field, hold, recs, song, ui, use_set)  # noqa: F401


# A list left with Return is over: the next hold is the menu.
@pytest.mark.parametrize('choice', ['Shuffle', 'Repeat', 'Group by: Album'])
def test_a_choice_left_with_return_is_not_the_next_holds(hold, recs, ui, choice):  # noqa: F811
    hold.now_playing([song(recs, i) for i in range(3)])
    hold.choose(choice)
    assert hold.menu() != PLAYING_ROWS
    ui.key(hold.dialog, KEY_RETURN)
    hold.hold()
    assert hold.menu() == PLAYING_ROWS and hold.title() == 'Song 1'


def test_an_album_lists_sorts_left_with_return_are_not_the_next_holds(hold, recs, ui):  # noqa: F811
    hold.songs_page('album_page', [recs(album=a, artist='The Beatles', kind=4, id_=i + 1) for i, a in enumerate(('Help!', 'Revolver'))],
                    sel=1, cls=0xf003)
    hold.open_menu()
    rows = hold.menu()
    hold.pick('Sort: Album')
    assert hold.title() == 'Sort'
    ui.key(hold.dialog, KEY_RETURN)
    hold.hold()
    assert hold.menu() == rows and hold.title() == 'Revolver'


def test_a_card_apps_options_left_with_return_are_not_now_playings(hold, recs, ui, fw):  # noqa: F811
    ui.window('addon_page')
    mn = fw.var('addon__mn', Mn)
    mn.n, mn.title, mn.text[0].value = 1, b'Song 2', b'Remove from Queue'
    fw.fn('qm_app', None)()
    assert hold.menu() == ['Remove from Queue']
    ui.key(hold.dialog, KEY_RETURN)
    hold.now_playing([song(recs, i) for i in range(3)])
    hold.hold()
    assert hold.menu() == PLAYING_ROWS and hold.title() == 'Song 1'


def test_hi_res_views_left_with_return_are_not_now_playings(hold, recs, ui):  # noqa: F811
    held.hires_button(hold)
    hold.hold()
    assert hold.menu() == ['Artists', 'Albums', 'All Songs']
    ui.key(hold.dialog, KEY_RETURN)
    hold.now_playing([song(recs, i) for i in range(3)])
    ui.press(at=0x2345678901)  # another press
    hold.hold()
    assert hold.menu() == PLAYING_ROWS


@pytest.mark.parametrize('shuffle, first', [(0, 'Play Next'), (3, 'Next Album'), (4, 'Next Album')])
def test_rate_is_in_the_playing_songs_menu_once_whatever_the_shuffle(hold, recs, ui, st, fw, shuffle, first):  # noqa: F811
    hold.now_playing([song(recs, i, album=a) for i, a in enumerate(('A', 'A', 'B'))])
    st('rate_win', C.c_void_p).value = hold.page
    advanced(fw, 0, shuffle)
    hold.hold()
    rows = hold.menu()
    assert rows[0] == first and rows.count('Rate') == 1
    if shuffle:
        assert rows[:3] == ['Next Album', 'Previous Album', 'Rate']


# Go to.
@pytest.mark.parametrize('row, kind, name', [('Go to Album', b'album', b'Abbey Road'), ('Go to Artist', b'artist', b'The Beatles')])
def test_go_to_on_a_card_apps_song_opens_the_apps_page(hold, recs, ui, fw, row, kind, name):  # noqa: F811
    from test_addon import Pg
    hold.now_playing([recs(path='/mnt/mmc/.foo/a.flac', title='A', album='Abbey Road', artist='The Beatles')] * 2)
    ap = fw.var('addon__ap', Ap)
    ap.n, a = 1, ap.a[0]
    a.id, a.name, a.bin, a.pid, a.launched, a.present = b'foo', b'Foo', b'/mnt/mmc/.foo/q2-foo', b'/tmp/q2-foo', 1, 1
    hold.card.files.update({'/mnt/mmc/.foo/q2app': b'name=Foo\ngoto=1\n', '/mnt/mmc/.foo/q2-foo': b'', '/tmp/q2-foo': b'1'})
    hold.choose(row)
    pg = fw.var('addon__pg', Pg)
    assert ui.nodes[ui.top()].name == 'addon_page' and ui.went == ['dialog/sortselect_dialog']  # the menu alone, no page of stock's
    assert pg.lv[0].op == b'goto' and pg.lv[0].args == b'\t' + kind + b'\t/mnt/mmc/.foo/a.flac' and pg.lv[0].title == name


def test_go_to_album_lists_its_own_albums_songs_of_two_with_one_name(fw, records):  # noqa: F811
    lib = albums.Library(fw)
    songs = albums.gh_songs(records)
    playing = records.song(album=b'Greatest Hits', artist=b'Queen', album_artist=b'Queen',
                           path=b'/m/Queen/GH/01.flac', id_=3)
    load = albums.Localclass(fw, lib, songs)
    fw.fn('queue_menu__qm_goto', None, C.c_void_p, C.c_int)(playing, 1)
    assert [C.string_at(a[0]) for _, a in fw.calls('navigator_to')] == [b'playerjumpinfo_page']
    assert load(0xff10) == 2 and load.shown() == [b'Queen 1', b'Queen 2']


# The picker and the editor.
@held.in_fork
@pytest.mark.parametrize('look, at', [(CLASSIC, 0), (MINIMAL, 340)])
def test_a_tap_where_classics_picker_shows_no_dots_picks_the_playlist(fw, ui, st, recs, mcl, look, at):  # noqa: F811
    """Stock's pick opens the playlist's More page for a tap on its row's three dots, by the tap's place."""
    use_set(st, look)
    menu = held.Hold(fw, ui, st, recs, mcl).now_playing([song(recs, i) for i in range(3)])
    ui.routes['localmusic/playlist_page'] = lambda ctx: ui.window('playlist_page')
    menu.choose('Add to Playlist')
    row = ui.child(ui.top(), 'button')
    ui.bind(row, EVT_CLICK, ui.fn('qm_playlist_pick'), row)
    log = held.stock_handler(PLAYLIST_PICK, 0)
    ui.click(row, 340)
    assert (log[0], log[2]) == (row, at)


def test_a_pick_while_an_add_is_checked_does_nothing(hold, recs, ui, fw):  # noqa: F811
    songs = [song(recs, i, track=i + 1) for i in range(3)]
    rows, _, lists = held.added(hold, recs, ui, fw, songs)
    lists.rows = [(1, field(songs[-1], REC_PATH))]  # part of the album is there: each song is looked up after the add

    def check(r, dest, *_):
        lists.now += SLICE_MS
        return (dest, field(r, REC_PATH)) in lists.rows
    fw.mock('checkPlayListExist', check)
    ui.click(rows[0])
    ui.due('pl_add_pass')
    assert len(lists.calls) == 3 and not ui.toasts and held.adding(ui) is not None  # all added, the check begun
    ui.click(rows[1])
    held.passes(ui)
    assert not lists.paths(2) and {dest for _, _, dest in lists.calls} == {1} and ui.toasts == ['Added to Playlist']


def test_the_add_songs_search_waits_for_done_and_lets_the_keyboard_go_first(editor, ui, fw):  # noqa: F811
    order = []
    fw.mock('input_method_request', lambda im, w, *_: order.append('keyboard') if not w else 0)
    editor.pick('Add Songs')
    editor.pick('Search')
    box = ui.lookup(editor.ple.page, 'search_edit', 1)
    ui.nodes[box].text = 't'
    ui.fire(box, O['EVT_VALUE_CHANGED'])
    assert not ui.due('ple_run') and ui.lookup(editor.ple.page, 'search_edit', 1) == box  # still typing
    ui.nodes[box].text = 'tw'
    ui.fire(box, EVT_IM_ACTION)
    assert order == ['keyboard'] and ui.lookup(editor.ple.page, 'search_edit', 1) == box  # gone before its box is
    ui.due('ple_run')
    assert editor.rows() == ['Search: tw', 'Two', 'Twenty']


def test_add_songs_asks_for_the_librarys_music_alone(editor, fw):  # noqa: F811
    """Audiobooks and podcasts are in no music list: the query leaves them out while library_music is set."""
    music, asked = fw.var('library_music', C.c_int), []
    fw.mock('getAllMusic', lambda *_: asked.append(music.value) or editor.table.fill(editor.table.library))
    editor.pick('Add Songs')
    assert asked == [1] and music.value == 0
