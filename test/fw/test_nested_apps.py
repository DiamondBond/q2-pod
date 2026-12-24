"""An app installed under .q2/apps/<id> (its q2app says relocatable=1) is read, updated and shown from there, never from
the card's root (docs/internals.md#card-apps, docs/apps.md): test_card_layout.py holds the moves between the two."""
import ctypes as C

import pytest

from test_addon import App, ap, bar_icon, goes, png, scan
from test_card_layout import APP, OLD, POD, PORTABLE, Volume
from test_netupdate import FOO, NEEDS_LIST, SOURCES, Store, app_zip, github, one_app, store_net
from test_onlinematch import More

NESTED = {APP + b'q2app': PORTABLE, APP + b'q2-foo': b'old', APP + b'userdata/save': b'keep'}


@pytest.mark.parametrize('tag', [{}, {POD + b'store/apps/foo.tag': b'1.0'}], ids=['put there by hand', 'from the Store'])
def test_the_store_updates_a_nested_app_where_it_is(fw, tag):
    card = Volume(fw, {**NESTED, **tag, SOURCES: b'me/q2-foo Foo\n'})
    store_net(fw, {**FOO, '.foo/q2app': PORTABLE})
    s = Store(fw, card)
    s.run()
    assert s.labels() == ['Update']
    s.click()
    assert s.run() == 0 and s.labels() == ['Installed']
    assert card.files[APP + b'q2-foo'] == FOO['.foo/q2-foo'] and card.files[APP + b'userdata/save'] == b'keep'
    assert not card.folder(OLD[:-1])


def test_a_nested_app_brings_the_app_it_needs(fw):
    card = Volume(fw, {SOURCES: NEEDS_LIST})
    zips = [app_zip(one_app('plex', PORTABLE + b'needs=vault\n')), app_zip(one_app('vault', PORTABLE))]
    store_net(fw, listed=NEEDS_LIST, api=[(0, 200, None, github('2.0', ('app.zip', len(z)))) for z in zips],
              zip=[(0, 200, None, z) for z in zips])
    s = Store(fw, card)
    s.run_click()
    assert s.run() == 0 and s.toasts[-1] == 'Also installing Vault, which Plex needs'
    assert s.run() == 0 and s.sh.job == 0 and s.labels() == ['Installed', 'Installed', 'Install']
    assert POD + b'apps/plex/q2-plex' in card.files and POD + b'apps/vault/q2-vault' in card.files


def test_a_nested_apps_status_bar_icon_is_its_own(fw):
    card = Volume(fw, {**NESTED, APP + b'bar.png': png(16, 16), APP + b'bar-on.png': png(20, 16), b'/tmp/q2-foo': b'1'})
    clock = [5000]
    fw.mock('time_now_ms', lambda *_: clock[0])
    assert scan(fw) == 1
    app = ap(fw).a[0]
    app.launched, app.launch_at = 1, clock[0]
    for state, icon, wide in ((b'bar=1\n', b'bar.png', 16), (b'bar=on\n', b'bar-on.png', 20)):
        card.files[b'/tmp/q2-foo.state'] = state
        clock[0] += 1000
        fw.fn('addon__poll_one', None, C.POINTER(App))(C.pointer(app))
        assert bar_icon(fw) == b'file://' + APP + icon and app.barw == wide


@pytest.mark.parametrize('flag, there', [(b'goto=1\n', 1), (b'', 0)])
def test_go_to_on_a_nested_apps_song_opens_its_page(fw, flag, there):
    Volume(fw, {**NESTED, APP + b'q2app': PORTABLE + flag})
    assert scan(fw) == 1
    assert goes(fw, APP + b'play/01.flac') == there


def test_a_nested_airplay_has_its_row_in_now_playings_more(fw):
    air = POD + b'apps/airplay/'
    card, more = Volume(fw, {air + b'q2app': PORTABLE}), More(fw)
    more.open()
    assert more.texts == []  # its files only half there
    card.files[air + b'q2-airplay'] = b'ELF'
    more.open()
    assert more.texts == ['AirPlay'] and more.restacked == [(C.addressof(more.item), 0)]
