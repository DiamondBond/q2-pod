"""playlist_repair.c: a playlist's song whose file is gone is pointed at its library twin on the card, on real
SQLite. One match, or the one with its file name; never a CUE track of another start, a path the playlist
already has, a file that is gone, or another playlist's row; a stop writes nothing."""
import ctypes as C
import sqlite3

from conftest import Card
from test_coverflow import SONGTABLE
from test_playlist_art import real_sqlite

PLAYLIST = ('create table playlist(id integer primary key,filename,fileurl,album,songer,style,name,composer,'
            'albumsonger,year,track,cd_num,time,time_end,time_create,Initial,bitdepth,samprate)')


class Repair(C.Structure):
    """playlist_repair.c's rp, field for field, as this build lays it out."""
    _fields_ = [('rows', C.c_void_p), ('slots', C.c_void_p), ('hits', C.c_void_p), ('mask', C.c_uint),
                ('cap', C.c_int), ('n', C.c_int), ('missing', C.c_int), ('repaired', C.c_int), ('cd', C.c_int),
                ('failed', C.c_int), ('nhits', C.c_int), ('caphits', C.c_int), ('page_rows', C.c_int),
                ('page_last', C.c_int), ('same', C.c_int), ('cancel', C.c_int), ('done', C.c_int), ('gen', C.c_uint),
                ('running', C.c_int), ('timer', C.c_uint), ('thread', C.c_ulong), ('owner', C.c_void_p), ('page', C.c_void_p)]


# the card's files
CARD = ['/mnt/mmc/New/a.flac', '/mnt/mmc/X/b1.flac', '/mnt/mmc/Y/b.flac', '/mnt/mmc/P/c1.flac',
        '/mnt/mmc/Q/c2.flac', '/mnt/mmc/R/d.flac', '/mnt/mmc/Z/album.flac', '/mnt/mmc/Z/other.flac',
        '/mnt/mmc/S/f.flac', '/mnt/mmc/W/rest.flac', '/mnt/mmc/V1/e.flac', '/mnt/mmc/V2/e.flac']
# the library's songs: (id, path, title, album, artist, CUE start, CUE end)
SONGS = [(1, '/mnt/mmc/New/a.flac', 'Alpha', 'Album', 'Band', 0, 0),
         (2, '/mnt/mmc/X/b1.flac', 'Beta', 'Album', 'Band', 0, 0),
         (3, '/mnt/mmc/Y/b.flac', 'Beta', 'Album', 'Band', 0, 0),       # the file name of row 102
         (4, '/mnt/mmc/P/c1.flac', 'Gamma', 'Album', 'Band', 0, 0),
         (5, '/mnt/mmc/Q/c2.flac', 'Gamma', 'Album', 'Band', 0, 0),     # two twins, neither named c.flac
         (6, '/mnt/mmc/R/d.flac', 'Delta', 'Album', 'Band', 0, 0),      # already in the playlist as row 105
         (7, '/mnt/mmc/Z/album.flac', 'Track 2', 'Album', 'Band', 120, 180),
         (8, '/mnt/mmc/Z/other.flac', 'Track 2', 'Album', 'Band', 0, 0),  # another start
         (9, '/mnt/mmc/S/f.flac', 'Foo', 'Album', 'Band', 0, 0),
         (10, '/mnt/mmc/T/h.flac', 'Hotel', 'Album', 'Band', 0, 0),     # not on the card
         (11, '/mnt/mmc/W/rest.flac', 'Track 9', 'Album', 'Band', 0, 0),  # its CUE start is not row 111's
         (12, '/mnt/mmc/V1/e.flac', 'Epsilon', 'Album', 'Band', 0, 0),   # two twins, both named e.flac
         (13, '/mnt/mmc/V2/e.flac', 'Epsilon', 'Album', 'Band', 0, 0)]
# the playlists' rows: (id, cd_num, path, title, album, artist, CUE start, CUE end); 201 is another playlist's
ROWS = [(101, 2, '/mnt/mmc/Old/a.flac', 'ALPHA', 'album', 'band', 0, 0),
        (102, 2, '/mnt/mmc/Old/b.flac', 'Beta', 'Album', 'Band', 0, 0),
        (103, 2, '/mnt/mmc/Old/c.flac', 'Gamma', 'Album', 'Band', 0, 0),
        (104, 2, '/mnt/mmc/Old/d.flac', 'Delta', 'Album', 'Band', 0, 0),
        (105, 2, '/mnt/mmc/R/d.flac', 'Delta', 'Album', 'Band', 0, 0),
        (106, 2, '/mnt/mmc/Old/album.flac', 'Track 2', 'Album', 'Band', 120, 180),
        (107, 2, '/mnt/mmc/Old/f.flac', 'Unknown', '', '', 0, 0),
        (108, 2, '/mnt/mmc/Old/g.flac', 'Gone', 'Album', 'Band', 0, 0),
        (109, 2, '/mnt/mmc/Old/h.flac', 'Hotel', 'Album', 'Band', 0, 0),
        (110, 2, '/usb/x.flac', 'Usb', 'Album', 'Band', 0, 0),
        (111, 2, '/mnt/mmc/Old/rest.flac', 'Track 9', 'Album', 'Band', 300, 360),
        (112, 2, '/mnt/mmc/Old/e.flac', 'Epsilon', 'Album', 'Band', 0, 0),
        (201, 3, '/mnt/mmc/Old/a.flac', 'Alpha', 'Album', 'Band', 0, 0)]


def build(path):
    db = sqlite3.connect(path)
    db.execute(PLAYLIST)
    db.execute(SONGTABLE)
    for i, url, title, album, artist, start, end in SONGS:
        db.execute('insert into songtable(id,filename,fileurl,album,songer,name,time,time_end,time_create) '
                   'values(?,?,?,?,?,?,?,?,?)',
                   (i, url.rsplit('/', 1)[1], url, album, artist, title, start, end, 100 + i))
    for i, cd, url, title, album, artist, start, end in ROWS:
        db.execute('insert into playlist(id,filename,fileurl,album,songer,name,cd_num,time,time_end,time_create) '
                   'values(?,?,?,?,?,?,?,?,?,?)',
                   (i, url.rsplit('/', 1)[1], url, album, artist, title, cd, start, end, 7))
    db.commit()
    db.close()


def rows_of(path):
    """id: (fileurl, name, cd_num, time, time_end, time_create)"""
    db = sqlite3.connect(path)
    got = {r[0]: r[1:] for r in db.execute('select id,fileurl,name,cd_num,time,time_end,time_create from playlist')}
    db.close()
    return got


def run_worker(fw, cd, cancel=0):
    r = fw.var('playlist_repair__rp', Repair)
    r.cd, r.cancel = cd, cancel
    fw.fn('playlist_repair__rp_worker', C.c_void_p, C.c_void_p)(None)
    return r


def test_keys_ignore_case_and_name_the_file(fw):
    tag = fw.fn('playlist_repair__rp_tag_key', C.c_ulonglong, C.c_char_p, C.c_char_p, C.c_char_p)
    name = fw.fn('playlist_repair__rp_name_key', C.c_ulonglong, C.c_char_p)
    tagged = fw.fn('playlist_repair__rp_tagged', C.c_int, C.c_char_p)
    assert tag(b'Alpha', b'Band', b'Album') == tag(b'ALPHA', b'band', b'album')
    assert tag(b'Alpha', b'Band', b'Album') != tag(b'Alpha', b'Band', b'Other')
    assert tag(b'Alpha', b'Band', None) == tag(b'Alpha', b'Band', b'')  # a missing tag is an empty one
    assert name(b'/mnt/mmc/A/01.flac') == name(b'/mnt/mmc/B/01.FLAC')
    assert name(b'/mnt/mmc/A/01.flac') != name(b'/mnt/mmc/A/02.flac')
    assert tagged(b'Alpha') and not any(tagged(t) for t in (b'Unknown', b'unknown', b'', None))


def test_each_missing_song_with_its_twin_is_repointed_and_the_rest_stay(fw, tmp_path):
    path = tmp_path / 'database.db'
    build(path)
    Card(fw, files={p: b'' for p in CARD})
    real_sqlite(fw, path)
    r = run_worker(fw, cd=2)
    got = rows_of(path)
    assert (r.done, r.failed, r.missing, r.repaired) == (1, 0, 10, 4)
    # one twin; two with one of them named as the file is; a CUE track of the same start; untagged by name
    assert got[101][:2] == ('/mnt/mmc/New/a.flac', 'Alpha') and got[101][5] == 101  # the twin's title and time_create
    assert got[102][0] == '/mnt/mmc/Y/b.flac'
    assert got[106][0] == '/mnt/mmc/Z/album.flac' and got[106][3:5] == (120, 180)
    assert got[107][:2] == ('/mnt/mmc/S/f.flac', 'Foo')
    # two twins and none named as the file; a path the playlist holds; no twin on the card
    for i in (103, 104, 108, 109, 111, 112):
        assert got[i][0] == next(row[2] for row in ROWS if row[0] == i)
    # the ids and cd_num stay; the other playlist's row and the USB row are not looked at
    assert sorted(got) == sorted(row[0] for row in ROWS)
    assert all(got[row[0]][2] == row[1] for row in ROWS)
    assert got[201][0] == '/mnt/mmc/Old/a.flac' and got[110][0] == '/usb/x.flac'


def test_a_stop_before_the_read_writes_nothing(fw, tmp_path):
    path = tmp_path / 'database.db'
    build(path)
    before = rows_of(path)
    Card(fw, files={p: b'' for p in CARD})
    real_sqlite(fw, path)
    r = run_worker(fw, cd=2, cancel=1)
    assert (r.done, r.failed, r.repaired) == (1, 0, 0)
    assert rows_of(path) == before


def test_a_row_moved_while_it_works_is_not_written_over(fw, tmp_path):
    """A reorder swaps two rows' ids (ple_move): the id read for a missing song is then another song's."""
    path = tmp_path / 'database.db'
    build(path)
    Card(fw, files={p: b'' for p in CARD})
    moved = []

    def swap(sql):
        if moved or not sql.startswith((b'begin', b'update')):
            return
        moved.append(1)
        db = sqlite3.connect(path)
        for old, new in ((101, 9), (110, 101), (9, 110)):
            db.execute('update playlist set id=? where id=?', (new, old))
        db.commit()
        db.close()
    real_sqlite(fw, path, swap)
    r = run_worker(fw, cd=2)
    got = rows_of(path)
    assert moved and r.repaired == 3  # the other three
    assert got[101][0] == '/usb/x.flac' and got[110][0] == '/mnt/mmc/Old/a.flac'


def test_the_write_lock_is_taken_once_for_all_the_rows(fw, tmp_path):
    """Once a row, it was taken back before a reorder that waits for it could come in."""
    path = tmp_path / 'database.db'
    build(path)
    Card(fw, files={p: b'' for p in CARD})
    _, sqls = real_sqlite(fw, path)
    assert run_worker(fw, cd=2).repaired == 4
    assert b' '.join(s.split()[0] for s in sqls if s[:5] in (b'begin', b'updat', b'commi')) == \
        b'begin update update update update commit'


def test_a_stop_keeps_the_rows_written(fw, tmp_path):
    path = tmp_path / 'database.db'
    build(path)
    Card(fw, files={p: b'' for p in CARD})

    def stop(sql):
        if sql.startswith(b'update'):
            fw.var('playlist_repair__rp', Repair).cancel = 1
    real_sqlite(fw, path, stop)
    assert run_worker(fw, cd=2).repaired == 1
    assert rows_of(path)[101][0] == '/mnt/mmc/New/a.flac' and rows_of(path)[102][0] == '/mnt/mmc/Old/b.flac'


def test_a_library_written_since_the_read_stops_it(fw, tmp_path):
    """A scan that came and went before the write: its ids are other songs'."""
    path = tmp_path / 'database.db'
    build(path)
    before = rows_of(path)
    Card(fw, files={p: b'' for p in CARD})
    gen = fw.var('library_gen', C.c_uint)

    def scan(sql):
        gen.value += sql.startswith(b'begin')
    real_sqlite(fw, path, scan)
    r = run_worker(fw, cd=2)
    assert gen.value == 1 and (r.failed, r.repaired) == (0, 0) and rows_of(path) == before


def test_without_a_poll_or_a_worker_nothing_starts(fw):
    Card(fw, files={'/tmp/mmc_add': b''})
    r, started, removed = fw.var('playlist_repair__rp', Repair), [], []
    repair = fw.fn('repair_playlist', None, C.c_void_p, C.c_int)
    fw.mock('fw_pthread_create', lambda *_: started.append(1) or 11)
    fw.mock('timer_remove', lambda t, *_: removed.append(t) or 0)
    fw.mock('timer_add', lambda *_: 0)
    repair(None, 2)
    assert not started and (r.running, r.timer) == (0, 0)
    fw.mock('timer_add', lambda *_: 7)
    repair(None, 2)
    assert started and removed == [7] and (r.running, r.timer) == (0, 0)


def test_a_commit_that_fails_saves_nothing_and_says_so(fw, tmp_path):
    path = tmp_path / 'database.db'
    build(path)
    before = rows_of(path)
    Card(fw, files={p: b'' for p in CARD})
    reader = sqlite3.connect(path)
    read = reader.cursor()  # open at its first row, it keeps the commit out past the busy timeout
    real_sqlite(fw, path, lambda sql: sql == b'commit' and read.execute('select id from playlist').fetchone())
    r = run_worker(fw, cd=2)
    reader.close()
    assert (r.failed, r.repaired) == (1, 0) and rows_of(path) == before



def test_the_poll_goes_on_until_the_worker_is_done(fw):
    r = fw.var('playlist_repair__rp', Repair)
    r.done, r.running, r.timer = 0, 1, 7
    assert fw.fn('playlist_repair__rp_poll', C.c_int, C.c_void_p)(None) == 8  # RET_REPEAT: no timer to make
    assert r.running == 1 and not fw.calls('timer_add')
