"""Crossfeed (docs/internals.md#crossfeed): which output it follows, headset.c's headset_headphones: Bluetooth,
or a headphone jack that is plugged in and not Line Out; never the USB DAC."""
import ctypes as C

import pytest

HEADPHONE, BLUETOOTH, USB = 0, 1, 2  # mclGetOutputWay


@pytest.mark.parametrize('way, output, bal, po, lineout, want', [
    (BLUETOOTH, 0, 0, 0, 0, 1),                     # Bluetooth: whatever the jacks say
    (USB, 1, 1, 1, 0, 0),                           # the USB DAC: never
    (HEADPHONE, 1, 1, 0, 0, 1), (HEADPHONE, 1, 0, 0, 0, 0),  # 4.4 mm, plugged in or out
    (HEADPHONE, 0, 0, 1, 0, 1), (HEADPHONE, 0, 1, 0, 0, 0),  # 3.5 mm, plugged in or out
    (HEADPHONE, 0, 0, 0, 0, 0),                     # no jack in
    (HEADPHONE, 0, 0, 1, 1, 0), (HEADPHONE, 1, 1, 0, 1, 0),  # Line Out: never
])
def test_crossfeed_follows_headphones_and_bluetooth_only(fw, way, output, bal, po, lineout, want):
    fw.mock('mclGetOutputWay', lambda *_: way)
    fw.var('g_headset_output', C.c_ubyte).value = output
    fw.var('g_bal_status', C.c_ubyte).value = bal
    fw.var('g_po_status', C.c_ubyte).value = po
    fw.var('g_output_way', C.c_ubyte).value = lineout
    assert fw.fn('headset_headphones', C.c_int)() == want
