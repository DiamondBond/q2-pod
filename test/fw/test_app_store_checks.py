"""The App Store's page and queue at the end of a check, and Setup's language pack on a card that never had Q2 Pod's folder
(docs/internals.md, App Store)."""
import ctypes as C

from conftest import block
from test_netupdate import (JOB_CHECK, SH_OK, Disk, Page, Store, install_ends, languages, store_net, waiting)


def test_a_check_begun_during_an_install_s_toast_ends_the_queue_its_new_list_would_mix_up(fw):
    """The apps waiting are kept by their places in the list, which the check replaces: none starts, or another app than the
    one pressed would be installed."""
    p = Page(fw, b'me/a', b'me/b', b'me/c')
    p.click(1)
    p.click(2)
    assert waiting(p) == [1]

    def toast(path, info, *_):
        p.toasts.append(C.string_at(info + 8).decode())
        if len(p.toasts) == 1:
            p.click(0)  # Check for Updates, in the toast's own loop
    fw.mock('navigator_to_with_context', toast)
    install_ends(p)
    assert p.sh.job == JOB_CHECK and waiting(p) == [1]  # b waits behind the check
    p.sh.next = p.table
    p.sh.next[1], p.sh.next[2] = p.table[2], p.table[1]  # GitHub's list has c before b now
    p.sh.n, p.sh.running, p.sh.result = 3, 0, SH_OK
    fw.fn('netupdate__sh_wait', C.c_int, C.c_void_p)(None)
    assert p.table[1].id == b'c' and waiting(p) == [] and p.sh.job == 0


def test_the_page_closed_during_a_check_is_not_touched_at_its_end(fw):
    view = block(fw, size=0x200)
    fw.mock('scroll_view_create', lambda *_: view)
    s = Store(fw, Disk(fw))
    s.net = store_net(fw)
    assert s.sh.view == view and s.sh.job == JOB_CHECK
    s.close()
    asked = []
    fw.mock('widget_get_prop_int', lambda w, k, d, *_: asked.append(w) or d)
    assert s.run() == 0 and view not in asked and not s.sh.view


def test_the_language_pack_installs_on_a_card_without_q2_pod_s_folder(fw):
    """Setup's More Languages is the first thing a new card may see: every folder above the download's is made."""
    disk = Disk(fw)
    s, stage = languages(fw, disk)
    s.close()
    folders, fopen = {b'/mnt/mmc'}, disk.fopen

    def mkdir(path, *_):
        path = C.string_at(path)
        if path in folders or path.rsplit(b'/', 1)[0] not in folders:
            return -1
        folders.add(path)
        return 0

    def opened(path, mode, *a):
        name = C.string_at(path)
        writes = C.string_at(mode)[:1] in b'wa' and name.startswith(b'/mnt/mmc/')
        return 0 if writes and name.rsplit(b'/', 1)[0] not in folders else fopen(path, mode, *a)
    fw.mock('fw_mkdir', mkdir)
    fw.mock('fw_fopen', opened)
    stage(1)
    assert s.run() == 0 and s.toasts[-1] == 'Languages is ready in System settings'
