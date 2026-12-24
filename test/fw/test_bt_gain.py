"""Bluetooth's volume while the headset keeps the level itself (docs/internals.md, Headset controls and volume): a source app's
sink adds none of its own, and a headset that took a level after refusing one is read at the usual pace again."""
import ctypes as C

import pytest

from conftest import O
from test_nav_loop import Headset, VolPoll, bt_link, stock_bytes  # noqa: F401 (fixture)
from test_source import SINK, VOLUME, playing


@pytest.mark.parametrize('level, gain', [(0, 100), (128, VOLUME)], ids=['the headset keeps it', 'no absolute volume'])
def test_a_source_on_bluetooth_gets_full_gain_while_the_headset_has_the_volume(fw, level, gain):
    """The app's file (its sink's device and volume) and the sink that plays already: 100, never the volume twice."""
    bt_link(fw)
    src, headset = playing(fw), Headset(fw, level)
    src.way = 1
    headset.btvol(VOLUME, VOLUME)
    src.poll()
    assert src.world.files[b'/tmp/q2-fm.out'] == b'plug:bluealsa %d\n' % gain
    assert [d for p, d, _ in src.sent if p == SINK][-1] == b'v' + bytes([gain])


def test_a_headset_that_takes_a_level_after_refusing_one_is_read_at_the_usual_pace(fw, stock_bytes):  # noqa: F811
    stock_bytes(0xa527f5, 1)  # stock responseSetVolume's level
    vol = VolPoll(fw, level=128, ready=False)
    fw.var('g_backlight_status', C.c_ubyte).value = 1
    fw.mock('device_set_volume', lambda v, *_: vol.headset.btvol(v, v) and 0)  # as stock's reaches it
    vol.headset.btvol(50, 50)  # refused: no absolute volume yet
    vol.headset.level = 64
    vol.clock.now += O['BT_VOLUME_SLOW_MS']
    vol.poll()
    vol.headset.level = 100
    vol.clock.now += 400
    vol.poll()
    assert fw.var('g_volume', C.c_ubyte).value == round(100 * 100 / 127)
