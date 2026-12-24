"""A card app stopped, removed, retried or held at an awkward moment (docs/internals.md#card-apps): an app that follows
Bluetooth or Wi-Fi, a sign-in sent before the app starts again, a row held while another works, the
library scan and import an app asks for, and a game left behind Now Playing."""
import ctypes as C
import struct

import pytest

from conftest import O, Config, Deques, block
from test_addon import (ADDON_ROWS, CENTRE, FOO_RUN, K_ERROR, K_READY, K_WAIT, KEY_DOWN, KEY_UP, LIB_DIR, NONE, PASSWORD, RETURN, Library, Page,
                        addon_poll, answered, ap, field, game_given_back, game_with_view, item, now_playing_opened, ringnav_key, row_walk, rows_of)
from test_addon_wifi import running_vpn, vpn
from test_nav_library_pages import long_span


def followed(fw):
    """An app that follows Bluetooth (bt=1), on and running, its page open; passes runs the follower some more."""
    p = Page(fw, b'name=Foo\nbt=1\n', opens=False)
    on = fw.var('g_bluetoothflag', C.c_ubyte)
    follow = fw.fn('addon_wifi_poll', None)

    def passes(bluetooth):
        on.value = bluetooth
        for _ in range(4):
            p.world.ms += 500
            follow()
        return p.world.of('system').count(FOO_RUN)
    del p.world.files[b'/tmp/q2-foo']
    assert passes(1) == 1
    p.world.files[b'/tmp/q2-foo'] = b'1234'
    fw.fn('addon_open', C.c_int, C.c_void_p, C.c_void_p)(0, None)
    return p, passes


@pytest.mark.parametrize('how', ['its own stop row', 'Stop on its page', 'ended by itself'])
def test_an_app_that_follows_bluetooth_stays_stopped_until_bluetooth_is_turned_on_again(fw, how):
    p, passes = followed(fw)
    if how == 'its own stop row':
        p.answer(rows=[(b'action', b'stop', b'Stop', b'', b'', b'')])
        p.click(0)
        p.answer()
    elif how == 'Stop on its page':
        p.answer(status=b'error', msg=b'Not now')
        assert p.top.state == K_ERROR
        p.click(1)
        assert p.toasts[-1] == b'Foo stopped'
    del p.world.files[b'/tmp/q2-foo']  # its loop is gone
    addon_poll(fw, p.world, 20000)
    assert ap(fw).a[0].launched == 0 and passes(1) == 1
    passes(0)
    assert passes(1) == 2


def test_an_app_taken_off_the_card_under_wifi_is_not_started_again(fw):
    world, link = running_vpn(fw)
    for name in b'q2app', b'q2-vpn':
        del world.files[b'/mnt/mmc/.vpn/' + name]
    del world.files[b'/tmp/q2-vpn']
    fw.fn('addon_forget', None, C.c_char_p)(b'.vpn')  # the App Store's Remove
    for _ in range(4):
        link.poll(1, 500)
    assert link.starts() == 1 and (vpn(fw).present, vpn(fw).launched) == (0, 0)


def test_a_page_opened_after_a_sign_in_waits_for_an_app_that_starts_again(fw):
    """A field's text is never sent twice; a list's request is."""
    p = answered(fw, rows=[PASSWORD])
    field(p, 0)
    p.answer(rows=[item(1, b'list')])
    p.ap.a[0].restart = 1
    p.click(0)
    p.answer(**NONE)
    assert p.top.state == K_WAIT and p.pg.again == p.world.ms + 500
    p.ap.a[0].restart = 0
    p.world.ms += 500
    p.tick()
    p.answer(rows=[item(2)])
    assert p.top.state == K_READY and p.cell(0, 2) == b'Row 2'


def test_a_row_held_while_another_works_gives_the_other_its_own_text_back(fw):
    rows = [item(1), item(2, hold=b'held')]
    p = answered(fw, msg=b'refresh', rows=rows)
    items, kids, written, _ = row_walk(p, rows)
    p.click(0)
    p.world.ms += 400
    p.tick()
    assert written == [(kids[items[0]][1], 'Working…'.encode())]
    p.sel = 1
    fw.mock('widget_get_prop_int', lambda w, key, default, *_: 1 if C.string_at(key) == b'_ringnav_index' else default)
    assert fw.fn('addon_hold', C.c_int, C.c_void_p)(p.page) == 1
    assert written[1:] == [(kids[items[0]][1], b'sub')] and p.request().endswith(b'\theld\n')


def test_covers_held_while_their_next_rows_come_do_nothing(fw):
    """The centre's row may not be the one it was: the covers up are read again after an action."""
    from test_coverflow import CLASSIC, Cf, Ui, themed
    themed(fw, CLASSIC), Ui(fw), Deques(fw)
    p = Page(fw)
    stack = [p.page]
    fw.mock('window_create', lambda *_: block(fw, size=4096))
    fw.mock('window_manager_get_top_window', lambda *_: stack[-1])

    def rows(at, n):
        return [(*r[:5], b'hold') for r in rows_of(at, n)]
    p.answer(msg=b'covers', rows=rows(0, ADDON_ROWS), cursor=b'50')
    p.answer(msg=b'covers', rows=rows(50, 20))
    cf, hold = fw.var('cf', Cf), fw.fn('addon_hold', C.c_int, C.c_void_p)
    stack.append(cf.page)
    struct.pack_into('<i', (C.c_char * 4096).from_address(cf.slide), O['SLIDE_INDEX'], 2)
    assert hold(cf.page) == 1 and p.request().endswith(b'\thold\n')
    p.answer(msg=b'refresh')
    assert p.request().endswith(b'\tmenu\n')
    p.answer(msg=b'covers', rows=rows(0, ADDON_ROWS), cursor=b'50')
    asked = p.request()
    assert p.pg.paging == 1 and hold(cf.page) == 0 and p.request() == asked
    p.answer(msg=b'covers', rows=rows(50, 20))
    assert p.pg.paging == 0 and hold(cf.page) == 1 and p.request().endswith(b'\thold\n')


def test_a_scan_over_before_the_next_look_is_ok_and_one_that_never_started_is_not(fw, monkeypatch):
    lib = Library(fw)
    monkeypatch.setattr(lib, 'poll', lambda: None)  # stock's dialog is over before a pass comes
    lib.lingers = True  # the scan still shows as the dialog's call returns
    lib.request(b'7\nscan\n')
    addon_poll(fw, lib.world)
    lib.scanning = False
    addon_poll(fw, lib.world)
    assert lib.scans == 1 and lib.answer() == b'7 ok\n'
    lib.dialog = False
    lib.request(b'8\nscan\n')
    addon_poll(fw, lib.world)
    addon_poll(fw, lib.world)
    assert lib.scans == 2 and lib.answer() == b"8 error Couldn't start the scan\n"


def test_an_import_reads_its_songs_under_the_watchdog_s_long_span(fw, power):
    lib, seen = Library(fw, 'a.m3u'), []
    asked, listing = long_span(power), lib.listing
    fw.mock('toolsGetDirectoryM3u8', lambda *a: seen.append(asked()) or listing(*a))
    lib.request(f'7\nimport {LIB_DIR}a.m3u\n'.encode())
    lib.poll()
    assert lib.imports == [[b'a.m3u']] and seen == [1]


def test_centre_and_return_together_over_now_playing_leave_the_game_behind_its_keys(fw):
    g, current = game_with_view(fw)
    assert g.start() == 1
    now_playing_opened(g, current)
    Config(fw, CENTRERETURN=14)
    window = C.create_string_buffer(b'window')
    fw.mock('widget_get_type', lambda *_: C.addressof(window))
    for kind, code in (KEY_DOWN, CENTRE), (KEY_DOWN, RETURN), (KEY_UP, CENTRE), (KEY_UP, RETURN):
        g.world.ms += 40
        ringnav_key(fw, kind, code)
    game_given_back(g, current)
    sent = len(g.sent)
    assert g.key(KEY_DOWN, CENTRE) == 1 and g.sent[sent:][0][1] == b'k d 218'
