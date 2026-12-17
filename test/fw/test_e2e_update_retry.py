"""A newer release appears between an interrupted Network Update and the listener's retry."""
from test_e2e_network import API, NEWER, PART, TAR, UPDATE_TAR, SystemUpdate, releases, w  # noqa: F401 (fixture)


def test_only_the_whole_new_release_reaches_stock_after_an_interrupted_update(w):
    w.ui.wifi = 3
    previous = b'the release already on the card'
    w.card.put(TAR, previous, count=False)
    page = SystemUpdate(w)
    half = len(UPDATE_TAR) // 2
    releases(w, cut=half)
    page.press()
    w.ui.run(500)
    assert w.ui.toasts == ["Can't reach GitHub"] and not w.calls('fwupdate_tf')
    assert w.card.tree() == {'update.tar': previous, 'update.tar.part': UPDATE_TAR[:half]}
    w.ui.destroy(page.page)

    # The new release has the same size but different bytes in both halves. Resuming the old
    # download can reach the advertised length, so only verification catches the mixed file.
    tag = '.'.join(str(int(NEWER.replace('.', '')) + 1))
    current = UPDATE_TAR[::-1]
    whole: list[bytes] = []

    def during(_sent):
        if len(w.card.files[PART]) == len(current):
            whole.append(w.card.files[PART])

    releases(w, tag=tag, tar=current, during=during)
    page = SystemUpdate(w)
    page.press()
    w.ui.run(500)
    assert API + tag in w.net.asked and whole == [UPDATE_TAR[:half] + current[half:]]
    assert w.ui.toasts[-1] == 'The download was damaged, try again' and page.text == 'tr:update_online'
    assert w.card.tree() == {'update.tar': previous} and not w.calls('fwupdate_tf')

    # The same button now starts clean. Only this attempt may replace the old tar and invoke stock.
    before = len(w.log)
    page.press()
    w.ui.run(500)
    assert len(whole) == 2 and whole[-1] == current
    assert w.card.tree() == {'update.tar': current}
    steps = [event for event in w.log[before:] if event[0] in ('fsync', 'rename', 'fwupdate_tf')]
    assert steps == [('fsync', PART), ('rename', PART, TAR), ('fsync', '/mnt/mmc'), ('fwupdate_tf',)]
