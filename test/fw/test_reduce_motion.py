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


def opened(ui):
    """Windows under the Appearance page, Return's way back: pages that slide, one that doesn't and a dialog."""
    under = {name: ui.add('window', None, (0, 0, 375, 320), name) for name in ('settings_page', 'coverflow_page', 'playing_page', 'wifi_page')}
    under['dialog'] = ui.add('dialog', None, (0, 0, 375, 320), 'confirminfo_dialog')
    for w in under.values():
        w.parent = ui.wm
        ui.wm.children.insert(0, w)
    for name, hint in (('settings_page', b'htranslate(duration=200)'), ('coverflow_page', b'split(duration=200)'), ('playing_page', b'htranslate')):
        under[name].props['anim_hint'] = hint
    return under


@pytest.mark.parametrize('index', THEMES)
def test_turned_on_the_pages_already_open_close_at_once(fw, index):
    """Appearance's row, in every theme: each open window's slide goes, since an empty anim_hint is both hints."""
    ui = D.Ui(fw)
    page = D.appearance(fw, ui, THEME=b'%d' % index)
    under = opened(ui)
    row = D.button_of(page.view(), 'Reduce Motion')
    assert D.readings(page.view())['Reduce Motion'] == 'Off'
    ui.click(row)
    assert D.readings(page.view())['Reduce Motion'] == 'On' and D.writes(fw)[-1] == ('REDUCEMOTION', 1)
    assert [under[n].props['anim_hint'] for n in ('settings_page', 'coverflow_page', 'playing_page')] == [b''] * 3
    assert 'anim_hint' not in under['dialog'].props
    ui.click(row)
    assert D.readings(page.view())['Reduce Motion'] == 'Off' and D.writes(fw)[-1] == ('REDUCEMOTION', 0)
    assert under['settings_page'].props['anim_hint'] == b''  # until it next opens


@pytest.mark.parametrize('index', THEMES)
def test_the_lock_screen_goes_at_once(fw, ui, index):
    """It slides away by a close hint of its own, stock's, and has no other."""
    slide = b'slide_left(duration=200,easing=cubic_out)'
    theme(fw, index, REDUCEMOTION=1)
    for on, left in ((1, b''), (0, slide)):
        switch(fw, on)
        w = ui.widget('window', ui.wm, name='saverscreen_page')
        w.props[b'close_anim_hint'] = slide
        fw.fn('navigation__motion_load', None, C.c_void_p, C.c_int)(w.at, 0)
        assert w.props == {**w.props, b'close_anim_hint': left} and b'anim_hint' not in w.props


# Windows
@pytest.mark.parametrize('np_anim', [0, 1])
@pytest.mark.parametrize('index', THEMES)
def test_windows_open_and_close_at_once(fw, ui, index, np_anim):
    """A page's slide (stock's own under Minimal, whose theme has no page hint), Now Playing's whatever Animate Now Playing
    says, and Cover Flow's split: no hint, or an empty one, is none in either direction. Off again, the next window has its motion."""
    theme(fw, index, NPANIM=np_anim, REDUCEMOTION=1)
    load = fw.fn('navigation__motion_load', None, C.c_void_p, C.c_int)
    cf_open = fw.fn('motion_open', None, C.c_void_p, C.c_char_p)
    fields = dict(host.tools_theme.motion_fields(host.tools_theme.builtins()[index]))
    hint = lambda kind: json.loads(fields[f'motion[MOTION_{kind}].hint'] or 'null')

    def window(name, **props):
        w = ui.widget('window', ui.wm, name=name)
        w.props.update({k.encode(): v for k, v in props.items()})
        return w

    def open_all():
        sliding, still = window('allmusic_page', anim_hint=b'htranslate'), window('wifi_page')
        playing, flow = window('playing_page'), window('coverflow_page')
        load(sliding.at, 0), load(still.at, 0), load(playing.at, 1), cf_open(flow.at, b'coverflow_page')
        return [w.props.get(b'anim_hint') for w in (sliding, still, playing, flow)]

    assert open_all() == [b'', None, None, None]
    switch(fw, 0)
    was = open_all()
    assert was[0] == (hint('PAGE') or 'htranslate').encode() and was[1] is None
    assert was[2] == (hint('PLAYING').encode() if np_anim and hint('PLAYING') else None)
    assert was[3] == (hint('COVERFLOW').encode() if hint('COVERFLOW') else None)


# Lists
@pytest.mark.parametrize('index', THEMES)
@pytest.mark.parametrize('way', [1, -1])
def test_a_level_and_homes_lists_jump_into_place(fw, index, way):
    """page_push (a folder, an artist's or card app's levels), one still sliding when the switch turned on at its rest."""
    CF.themed(fw, index, REDUCEMOTION=1)
    ui = CF.Ui(fw)
    lv = ui.make(0, 'list_view', 180, 48, 375, 200)
    view = ui.make(lv, 'scroll_view')
    push = fw.fn('page_push', C.c_int, C.c_void_p, C.c_int)
    assert push(view, way) == 0 and not ui.animators
    moves = CF.themed(fw, index)['motion.inplace.ms']
    assert ui.at(lv)[0] == (0 if moves else 180)
    switch(fw, 0)
    assert push(view, way) == bool(moves) and len(ui.animators) == bool(moves)


def test_homes_settings_list_shows_in_place(fw):
    _, ui, h, home = CF.home_open(fw, REDUCEMOTION=1)
    click, ctx = ui.handlers(h.rows['img_settings'])[0]
    rest = ui.at(h.sets)
    ui.animators.clear()
    C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(click)(ctx, 0)
    assert ui[h.sets].visible and not ui.animators and ui.at(h.sets)[0] == 0 and ui.at(h.sets)[1:] == rest[1:]


def test_a_list_comes_back_at_its_place_without_a_glide(fw, ui):
    theme(fw, 0, REDUCEMOTION=1)
    chosen(fw, ui, Page(ui, titles(40)), 25)
    ui.glides.clear()
    again = Page(ui, titles(40))
    paint(fw, again)
    assert again.selected == 25 and again.shows(25) and not ui.glides and again.offset
    switch(fw, 0)
    last = Page(ui, titles(40))
    paint(fw, last)
    assert len(ui.glides) == 1 and last.shows(25)


@pytest.mark.parametrize('on', [0, 1])
def test_the_selection_does_not_bump_at_a_lists_end(fw, ui, on):
    theme(fw, 0, REDUCEMOTION=on)
    page = Page(ui, titles(30))
    L.to_end(fw, ui, page)
    canvas = L.Canvas(fw)

    def selection():
        canvas.fills.clear(), canvas.rounds.clear()
        paint(fw, page, canvas.at)
        return canvas.fills.copy(), canvas.rounds.copy()
    before = selection()
    assert any(before)
    key(fw, ui, KEY_NEXT, ui.now + L.SLOW)
    assert page.selected == 29 and (selection() == before) == on


@pytest.mark.parametrize('code, lands', [(KEY_NEXT, 3), (KEY_PREV, 1)])
def test_a_carousels_tick_lands_at_once(fw, ui, code, lands):
    """carousel_glide: Home's carousel, and Cover Flow's steps, taps and the glide a lifted finger leaves."""
    theme(fw, 1, REDUCEMOTION=1)
    home = Carousel(fw, ui)
    key(fw, ui, code)
    assert fw.calls('slide_menu_set_value')[-1][1][:2] == (home.menu.at, lands)
    assert not home.started and not home.blocks and home.menu.int(O['SLIDE_OFFSET']) == 0


def test_a_finger_let_go_short_of_the_next_card_puts_this_one_back_and_repaints(fw, ui):
    """The index stays, so stock's setter repaints nothing."""
    theme(fw, 1, REDUCEMOTION=1)
    home = Carousel(fw, ui)
    home.live(-30)
    before = len(fw.calls('widget_invalidate_force'))
    assert fw.fn('carousel_glide', C.c_int, C.c_void_p, C.c_int, C.c_uint, C.c_int)(home.menu.at, 0, 250, 0) == 0
    assert home.menu.int(O['SLIDE_OFFSET']) == 0 and home.menu.int(O['SLIDE_INDEX']) == 2
    assert [a[0] for _, a in fw.calls('widget_invalidate_force')[before:]] == [home.menu.at]


def test_a_carousel_gliding_as_it_turns_on_lands_at_the_next_step_and_glides_again_off(fw, ui):
    home = Carousel(fw, ui)
    key(fw, ui, KEY_NEXT)
    running = home.menu.ptr(O['SLIDE_ANIMATOR'])
    home.live(-home.stride * 2 // 5)
    switch(fw, 1)
    glide = fw.fn('carousel_glide', C.c_int, C.c_void_p, C.c_int, C.c_uint, C.c_int)
    assert glide(home.menu.at, -2 * home.stride, 250, O['EASE_FOLLOW']) == 0
    assert home.destroyed == [running] and home.menu.ptr(O['SLIDE_ANIMATOR']) == 0 and home.menu.int(O['SLIDE_OFFSET']) == 0
    assert fw.calls('slide_menu_set_value')[-1][1][:2] == (home.menu.at, 4)
    switch(fw, 0)
    started = len(home.started)
    assert glide(home.menu.at, -home.stride, 250, 0) == 1 and len(home.started) == started + 1
