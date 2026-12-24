"""Where Upload Scrobbles and Link Last.fm lead with half a set-up (docs/internals.md#scrobbling): Q2 Pod's own API pair, a pair
with no login, and an upload after a login was refused and linked again."""
import ctypes as C

import pytest

import test_nav_library_pages as library
from test_nav_library_pages import ui  # noqa: F401
from test_scrobble import (ACCOUNT, HEADER, LOG, Fm, Link, Net, Upload, app_pair, config, failing, line, upload)


def test_link_last_fm_opens_with_q2_pods_own_pair_on_a_card_without_one(fw):
    app_pair(fw)
    link = Link(fw, {})
    C.memset(C.addressof(link.fm), 0, C.sizeof(Fm))
    fw.mock('window_create', lambda *_: 77)
    fw.mock('timer_add', lambda *_: 3)
    fw.fn('lastfm_link', C.c_int, C.c_void_p, C.c_void_p)(None, None)
    assert link.toasts == [] and len(link.threads) == 1 and link.fm.page == 77  # a code asked for
    assert (link.fm.api, link.fm.secret, link.fm.previous) == (b'appkey', b'sec', b'')


@pytest.mark.parametrize('token', [b'', b'tok'])
def test_upload_with_a_pair_and_no_login_opens_link_last_fm(fw, ui, token):  # noqa: F811
    scrobbler = library.Scrobbler(fw, token=token)
    scrobbler.values.update({b'API_KEY': b'key', b'API_SECRET': b'sec'})
    library.call(fw, 'upload_scrobbles')
    assert ui.toasts == [] and ui.name[ui.top()] == 'qrcode_page' and not ui.pending('upload_wait')
    assert scrobbler.threads == [ui.fn('authorize')]  # the link's, no upload's


def test_an_upload_with_no_connection_after_a_refused_login_was_linked_is_only_a_failure(fw):
    log = HEADER + line()
    refused = failing(lambda url, body, code, text: (403, '{"error":4,"message":"No"}') if 'getMobile' in body else (code, text))
    (_, result, _), card, net = upload(fw, log, reply=refused)
    assert result == -2  # Link Last.fm asks for an approval
    config(fw, {**ACCOUNT, ('LASTFM', 'SESSION_KEY'): 'SK9'})  # given
    net.reply = lambda url, body: (None, '')
    assert Upload(fw).run() == (1, -1, 0) and card.files[LOG] == log
    net.reply = Net.ok
    assert Upload(fw).run() == (1, 1, 1)
