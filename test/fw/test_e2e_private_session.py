"""End to end, Private Session switched while a song plays (docs/manual/guide.html, Private Session): what is heard with it on is
never logged as a listen, the song playing at the switch included, and an open Now Playing says so at once. The Q2 is
test_e2e_library's."""
import ctypes as C

import pytest

from conftest import POD
from test_e2e_library import music_card, q2  # noqa: F401 (q2)
from test_scrobble import INI, LOG

SECONDS = 200  # a listen counts at half of it


def private(q):
    """System settings → Private Session: its row's tap."""
    q.fw.fn('pod_click', C.c_int, C.c_void_p, C.c_void_p)(POD['POD_PRIVATE'], None)


def logged(q):
    """The titles in the scrobble log."""
    return [line.split(b'\t')[2].decode() for line in q.disk.files.get(LOG, b'').splitlines() if not line.startswith(b'#')]


def playing(q2, heard):  # noqa: F811
    """Alpha's album of three from its first song, Dawn, heard so far."""
    files, tags = music_card()
    for path in tags:
        tags[path]['seconds'] = SECONDS
    files[INI] = b''  # there, the accounts in q.config
    q = q2(files, tags, config={'TOKEN': 'tok'})
    q.update()
    q.albums()
    q.open_album('First', 'Alpha')
    q.pick('Dawn')
    q.play_for(heard)
    return q


@pytest.mark.parametrize('heard', [30, SECONDS // 2 - 1])
def test_a_song_playing_as_private_session_goes_on_is_no_listen_and_the_next_after_it_is(q2, heard):  # noqa: F811
    q = playing(q2, heard)
    assert q.now_playing()[0] == '1 of 3'
    private(q)
    assert q.now_playing()[0] == 'Private'
    q.play_for(SECONDS - heard + 30)
    assert logged(q) == []  # Dawn, and Noon so far
    private(q)
    assert q.now_playing()[0] == '2 of 3'
    q.play_for(2 * SECONDS - 30)
    assert logged(q) == ['Dusk']  # Noon began private


def test_a_private_session_turned_on_and_off_at_once_still_leaves_the_song_playing_out(q2):  # noqa: F811
    q = playing(q2, 30)
    private(q)
    private(q)  # before the next look at the player
    q.play_for(2 * SECONDS - 30)
    assert logged(q) == ['Noon']
