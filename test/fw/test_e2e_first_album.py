"""First boot after installation, Setup, a library scan and an album across a restart."""
import ctypes as C

import pytest

from conftest import O
from test_e2e_library import LOCATION, PAUSED, SONG, STOPPED, TRACK, q2, text_of  # noqa: F401 (q2: fixture)
from test_setup import TIPS, arrive, keyless, lit, reach


@pytest.mark.parametrize('memory_play', [TRACK, LOCATION], ids=['track', 'location'])
def test_the_first_album_after_setup_resumes_on_the_right_disc(fw, library, tmp_path, q2, memory_play):
    # The stock Memory Playback setting is already on. Q2 Pod has never run Setup.
    flash = keyless(PLAYSET_MEMORYPLAY=str(memory_play))
    home = arrive(fw, library, tmp_path, flash)
    assert home.top() == 'setup_page'
    reach(home, 'Tips')
    home.tapped(TIPS[0][0])
    assert home.top() == 'home_page' and flash.get('Q2POD', 'SETUP') == '0'

    # Two recordings with the same title, a restarted track number and the files scanned out of order.
    paths = [f'/mnt/mmc/Music/Live/{name}.flac' for name in ('Opening', 'Part A', 'Part B')]
    tags = {path: dict(title=title, album='Live', artist='Alpha', album_artist='Alpha',
                       disc=disc, track=track, seconds=SONG)
            for path, title, disc, track in zip(paths, ['Opening', 'Encore', 'Encore'], [1, 1, 2], [1, 2, 1])}
    flash.files.update({path: b'\0' * 64 for path in reversed(paths)})

    def player(database=None):
        """Give the library model the same running firmware and flash as Setup."""
        home.var('g_memory_play').value = int(flash.get('PLAYSET', 'MEMORYPLAY'))
        q = q2(flash.files, tags, firmware=home.fw, library=database)
        home.fw.mock('toolsReadConfig', home.read_config)
        return q

    q = player()
    q.update()
    assert q.albums() == [('Live', 'Alpha')]
    assert q.open_album('Live', 'Alpha') == ['Opening', 'Encore', 'Encore']
    q.pick('Opening')
    q.play_for(SONG + 11)
    assert q.opened == paths[:2] and q.elapsed() == 11
    q.call('save_memoryplay_info')

    # As in test_e2e_library.restart, stock's mapped player globals outlive a firmware load.
    C.memset(O['MCL_POOL'], 0, O['MCL_FD'] + 4 - O['MCL_POOL'])
    home.power_on()
    try:
        home.home()
        q = player(q.library)
        queue = q.boot_resume()  # Home restores playback before Setup's first lit UI pass
        assert [text_of(r, 'path') for r in q.deques[queue]] == paths
        assert q.status == PAUSED and q.opened == [paths[1]]
        lit(home)
        q.play_for(2)
        assert home.top() == 'home_page' and not q.fw.calls('window_create')
        offset = 11 if memory_play == LOCATION else 0
        assert q.status == PAUSED and q.elapsed() == offset
        q.call('player_play_pause')
        q.play_for(SONG - offset)
        assert q.opened == paths[1:] and q.elapsed() == 0
        q.play_for(SONG)
        assert q.opened == paths[1:] and q.status == STOPPED
    finally:
        home.close()
