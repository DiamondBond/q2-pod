"""Reduce Motion (Appearance, Q2POD REDUCEMOTION; docs/internals.md#reduce-motion): what each motion does with it on, off again,
and turned on or off with the motion running. Classic's flip and the cover's flights are test/coverflow.py's and test/patch.py's,
the startup GIF test/build.py's, the backup test_setup.py's."""
import ctypes as C
import json

import pytest

import host
import test_coverflow as CF
import test_nav_display_library as D
import test_nav_lists as L
import test_nav_painters as P
import test_visualizer as V
from conftest import O, pod_value
from test_card_theme import card  # noqa: F401 (a fixture)
from test_lock_glance import Bitmaps, Clock as LockClock, Glance, Lcd, fronted, ground, now, poll as lock_poll, run, touch, DOWN, WALLS, AURORA  # noqa: F401
from test_nav_lists import KEY_NEXT, KEY_PREV, Carousel, Page, chosen, key, paint, theme, titles, ui  # noqa: F401 (ui: a fixture)
from test_nav_loop import Clock, stock_bytes  # noqa: F401 (stock_bytes: a fixture)
from test_nav_paint import Canvas, rect, world  # noqa: F401 (world: a fixture)
from test_nav_painters import g
from test_theme_motion import CELL, COLOURS, HUBS, NP_FILES, PAUSED, PLAYING, SELECT_TEXT, TEXT, TWINKLES, X0, Y0, Np, Rows, fade_at, home_rows, px
from test_theme_pictures import cover_page, png, poll  # noqa: F401 (poll: a fixture)

THEMES = [t['index'] for t in host.tools_theme.builtins()]
TILES = {'select.png': png(12, 32, kind=6), 'select2.png': png(12, 32, kind=6)}


def switch(fw, on):
    """Turned on or off with config.ini already read, what is open and running left as it is."""
    fw.fn('pod_settings', None)()
    fw.var('settings__reduce_motion', C.c_int).value = on


# The setting
@pytest.mark.parametrize('stored, on', [(None, 0), (b'0', 0), (b'1', 1), (b'2', 0), (b'x', 0)])
def test_it_is_off_until_turned_on(fw, stored, on):
    L.AllKeysConfig(fw, **({} if stored is None else {'REDUCEMOTION': stored}))
    assert pod_value(fw, 'POD_REDUCE_MOTION') == on
