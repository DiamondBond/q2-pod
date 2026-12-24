"""Hide Track Info (docs/internals.md#bluetooth) when the headphones change while a song's record is being made."""
import ctypes as C
import struct

from test_btmeta import CAR, HOME, Receiver, links, named


def test_a_record_begun_for_the_last_headphones_is_not_written_for_the_ones_that_hide(fw):
    """Bluetooth's own thread asks for a refresh as the link changes, whatever the UI's pass is doing."""
    r = Receiver(fw, BTH1A2B3C4D5E6F=1)
    links(fw, (3, HOME))

    def changes(sec, total, *_):
        C.memmove(total, struct.pack('<i', 200), 4)
        fw.mock('player_playtime_and_length', lambda sec, total, *_: C.memmove(total, struct.pack('<i', 200), 4) and 0)
        links(fw, (3, CAR))
        fw.fn('btmeta_refresh', None)()
        return 0
    fw.mock('player_playtime_and_length', changes)
    assert r.poll() is None
    record = r.poll(ms=1)  # the next pass, at once
    assert record.startswith(b'status=Playing\ntitle=Q2 Pod\nartist=\n') and not named(record)
