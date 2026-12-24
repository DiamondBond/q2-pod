"""What a source app's Now Playing shows while its song is scrubbed (docs/internals.md#card-apps, seek=1): the times and
the bar at the place the wheel is on, the bar white, from the second Centre until the seek is sent."""
import ctypes as C

from conftest import O
from test_peq_page import Canvas
from test_source import PAUSED_TRACK, scrubbing

WHITE = 0xffffffff


def test_the_wheel_moves_the_times_and_the_bar_while_a_source_scrubs(fw):
    src, np, press = scrubbing(fw)
    redrawn = []
    fw.mock('widget_invalidate_force', lambda w, *_: redrawn.append(w))
    fw.mock('canvas_fill_rounded_rect', lambda *_: -1)  # no vgcanvas: square corners at the same places
    src.heard(b'fm', PAUSED_TRACK)  # held at 5 s of 200 s
    np.tick()

    def played():
        """The bar's played part as it paints: its colour and width."""
        canvas = Canvas(fw)
        fw.fn('source_paint', None, C.c_void_p, C.c_void_p)(np.ui.bar, canvas.p)
        (_, _, _, bar, _), (color, x, _, w, _) = canvas.rects
        assert bar == O['SPOT_BAR_W'] and x == 0
        return color, w

    def times():
        return np.w.text[np.ui.elapsed], np.w.text[np.ui.remain]
    color, width = played()
    assert times() == ('0:05', '-3:15') and color != WHITE
    press(O['KEY_CENTER'])
    redrawn.clear()
    press(O['KEY_CENTER'])
    assert np.ui.scrub and redrawn == [np.ui.bar] and played() == (WHITE, width)  # white at once, in its place
    for _ in range(19):
        press(O['KEY_NEXT'])
    assert times() == ('1:40', '-1:40') and played() == (WHITE, O['SPOT_BAR_W'] // 2)
    press(O['KEY_CENTER'])
    assert src.to(b'fm') == [b'S100000'] and played()[0] == color
