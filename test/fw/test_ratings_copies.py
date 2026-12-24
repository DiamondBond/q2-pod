"""The card's ratings copy between two Q2s (docs/internals.md#ratings): a rating given while a winning copy takes My Fav
rows out, artists whose names the copy can't hold, and a long copy that still wins."""
import ctypes as C

import pytest

from conftest import O, st  # noqa: F401
from test_nav_loop import (M, OLDER, RC_END, RC_FILE, RC_HEADER, RC_MINE, THEIRS, THEIRS_WON, Library, hearts, key_line, rc_end,
                           two_q2s)


def test_a_rating_given_while_a_winning_copy_clears_favourites_stops_it(fw, st):  # noqa: F811
    lib = two_q2s(fw, THEIRS + rc_end(OLDER))
    for _ in range(100):
        lib.clock.now += 1000
        lib.poll()
        if lib.deletes:
            break
    assert len(lib.deletes) == 1  # one favourite cleared there is out, one to go
    lib.rate(M + b'gone.flac', 4)
    assert lib.run(100) and len(lib.deletes) == 1
    songs, albums, artists = hearts(lib)
    assert (songs['gone'], songs['mine'], songs['both']) == (4, 5, 5) and albums[1] == 2 and artists[1] == 3  # this Q2's stay
    assert b'song\t4\t' + M + b'gone.flac\t\n' in lib.copy() and b'song\t5\t' + M + b'mine.flac\t\n' in lib.copy()


@pytest.mark.parametrize('name', [b'Ban\td', b'Ban\nd', b'Ban\rd'])
def test_an_artist_whose_name_would_break_a_line_keeps_its_hearts_over_the_card(fw, st, name):  # noqa: F811
    lib = Library(fw)
    lib.song(b'/mnt/mmc/a.flac', songer=name)
    key = fw.fn('artist_id', C.c_uint, C.c_char_p)(name)
    assert lib.keep_fn(2, key, 4) == 1
    assert lib.run() and lib.copy() == RC_HEADER + key_line(4, 2, key) + RC_END
    lib.keep_fn(2, key, 0)  # a reset, the card left in
    del lib.card.files[RC_MINE]
    fw.fn('ratings_copy_due', None)()
    assert lib.kept(2, key) == 0 and RC_FILE in lib.card.files
    assert lib.run() and lib.kept(2, key) == 4


def test_a_copy_over_half_its_bound_still_wins(fw, st):  # noqa: F811
    """Its lines are read twice, to add and then to clear: they count once towards the most a copy may hold."""
    lib = two_q2s(fw, THEIRS + b'artist\t5\tBand\n' * (O['RATE_SLOTS'] // 2 + 1) + rc_end(OLDER))
    assert lib.run(600) and hearts(lib) == THEIRS_WON and len(lib.deletes) == 2
