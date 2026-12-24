"""Hide Duplicate Songs and Hide Duplicate Albums (docs/internals.md#cover-flow) where the covers use them: an opened
cover's songs, All Albums, and the album count Home shows, which stays the library's."""
import ctypes as C

import pytest

from faults import library  # noqa: F401 (a fixture, by name)
from test_albums_kept import lib  # noqa: F401 (lib: a fixture)
from test_coverflow import ARTIST_ALBUMS, MINIMAL, Cf, Fx, themed
from test_e2e_library import q2  # noqa: F401 (a fixture)
from test_nav_library_pages import Files, field, song, ui  # noqa: F401 (song and ui: fixtures)


@pytest.fixture
def held_twice(fw, ui, song):  # noqa: F811
    """An artist's covers of two albums, each with a song the card holds twice; opens with the switch at hide."""
    def opened(hide):
        themed(fw, MINIMAL, CFDUPSONGS=hide)
        Files(fw)
        made = {}
        for album in (b'Blue', b'Red'):
            made[album] = [song(b'/m/%s/%d.%s' % (album, n, kind), b'Song %d' % n, b'Joni', album, track=n)
                           for n, kind in ((1, b'flac'), (1, b'mp3'), (2, b'flac'))]
        staging = fw.var('fw_ctx_tools_pdeq_directory', C.c_uint)

        def load(name, *_):
            rows = made[C.string_at(name)]
            ui.deques[staging.value].extend(rows)
            return len(rows)
        fw.mock('getMusicByAlbum', load)
        c = fw.var('cf', Cf)
        page = ui.new('window_create', 0, 0, 0, 0, 0)
        c.page, c.body, c.covers, c.scoped = page, page, ui.new('view', page, 0, 0, 0, 0), ARTIST_ALBUMS
        c.albums = ui.deques.new([song(b'/m/%s/1.flac' % a, b'Song 1', b'Joni', a, id_=k + 1) for k, a in enumerate(made)])
        fw.var('fx', Fx).frame = 1
        return c
    return opened


@pytest.mark.parametrize('hide, songs', [('0', [b'1.flac', b'1.mp3', b'2.flac']), ('1', [b'1.flac', b'2.flac'])])
def test_an_opened_cover_lists_a_song_held_twice_once_while_copies_are_hidden(fw, ui, held_twice, hide, songs):  # noqa: F811
    c = held_twice(hide)
    c.album = 0
    fw.fn('coverflow__to_tracks', C.c_int, C.c_void_p)(None)
    assert [field(r, 'path') for r in ui.deques[c.tracks]] == [b'/m/Blue/' + s for s in songs]
    assert len(ui.kids[ui.view(c.page)]) == len(songs)


@pytest.mark.parametrize('hide, songs', [('0', [b'1.flac', b'1.mp3', b'2.flac']), ('1', [b'1.flac', b'2.flac'])])
def test_all_albums_plays_a_song_held_twice_once_while_copies_are_hidden(fw, ui, held_twice, hide, songs):  # noqa: F811
    held_twice(hide)
    fw.fn('coverflow__play_all', C.c_int, C.c_void_p)(None)
    (queue, at, _), = ui.played
    assert [field(r, 'path') for r in queue] == [b'/m/%s/%s' % (a, s) for a in (b'Blue', b'Red') for s in songs] and at == 0


def test_homes_album_count_is_the_librarys_while_copies_are_hidden(lib):  # noqa: F811
    """coverflow_count is Home's quick count, the covers' own list when that is every album, and -1 when Home must ask."""
    q, _ = lib
    q.library.tags['/mnt/mmc/Music/MP3/Zeta Live/01 D.mp3'] = dict(q.library.tags['/mnt/mmc/Music/Zeta/Live/01 D.flac'], album_artist='')
    q.disk.files['/mnt/mmc/Music/MP3/Zeta Live/01 D.mp3'] = b'\0' * 64
    q.update()
    q.fw.fn('cf_restyle', None)()
    opened, closed = (q.fw.fn(f, C.c_int, C.c_void_p, C.c_void_p) for f in ('coverflow_open', 'coverflow__closed'))
    c, gen, counts = q.fw.var('cf', Cf), q.fw.var('library_gen', C.c_uint), []
    for hide in '0', '1', '0':
        q.st('pod_read').value, q.config['CFDUPALBUMS'] = 0, hide
        opened(None, None)
        counts.append((q.fw.fn('coverflow_count', C.c_int, C.c_uint)(gen.value), len(q.deques[c.albums])))
        closed(c.page, None)
        c.page = None
    (every, shown), (hidden, fewer), last = counts
    assert every == shown and fewer == shown - 1 and hidden == -1 and last == (every, shown)
