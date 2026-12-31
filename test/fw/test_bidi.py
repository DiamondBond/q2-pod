"""Stock's visual copy of a right-to-left string, as drawn by the album and lyric painters, and an edit's text
cursor in one."""
import ctypes as C

import pytest

from conftest import O, high_halves, libc, rgba
from test_lyrics import TEXT, X, lit_page
from test_nav_lists import Canvas, TRACK
from test_nav_painters import mapped
from test_nav_playing import wide


def bidi(fw, at=0, result=0):
    """Stock's bidi_t starts with a pointer then its length. The host reads the two words as one
    pointer, so a visual copy of n characters lives at n << 32, with n also its length."""
    fw.mock('bidi_init', lambda *_: 0)
    fw.mock('bidi_type_from_name', lambda *_: 0)
    fw.mock('bidi_log2vis', lambda buf, *_: setattr(C.c_void_p.from_address(buf), 'value', at) or result)
    fw.mock('bidi_deinit', lambda *_: 0)
    return fw.fn('bidi_visual', C.c_int, C.c_void_p, C.c_uint, C.c_void_p)


@pytest.mark.parametrize('code, rtl', [
    (0x58f, False), (0x590, True), (0x8ff, True), (0x900, False),
    (0xfb1c, False), (0xfb1d, True), (0xfdff, True), (0xfe00, False),
    (0xfe6f, False), (0xfe70, True), (0xfeff, True), (0xff00, False),
])
def test_only_the_right_to_left_ranges_ask_stock_to_reorder(fw, code, rtl):
    visual = bidi(fw, result=-1)
    assert not visual(wide('A' + chr(code)), 2, None)
    assert bool(fw.calls('bidi_init')) == bool(fw.calls('bidi_deinit')) == rtl


@pytest.mark.parametrize('result, at', [(-1, 0), (0, 0), (0, 3 << 32)])
def test_a_missing_or_short_visual_copy_leaves_the_output_alone(fw, result, at):
    out = wide('kept')
    visual = bidi(fw, at, result)
    assert not visual(wide('שלום'), 4, out) and list(out) == list(wide('kept'))
    assert [name for name, _ in fw.calls() if name.startswith('bidi_')] == [
        'bidi_type_from_name', 'bidi_init', 'bidi_log2vis', 'bidi_deinit']


LONG = high_halves(1).start


def test_the_visual_copy_has_exactly_the_input_length(fw):
    at = LONG << 32
    text = 'א' * (LONG - 1) + 'ב'
    with mapped((at, 4 * LONG)):
        C.memmove(at, wide(text[::-1]), 4 * LONG)
        out = wide('?' * LONG + '!')
        assert bidi(fw, at)(wide(text), LONG, out) == 1
        assert list(out) == list(wide(text[::-1] + '!'))
        assert len(fw.calls('bidi_deinit')) == 1


@pytest.fixture
def word(fw):
    if hasattr(libc, '__asan_init'):
        pytest.skip("ASan's shadow reserves the addresses whose high word fits a short bidi_t length")
    text = 'שלום'
    at = len(text) << 32
    with mapped((at, 4096)):
        C.memmove(at, wide(text[::-1]), 4 * len(text))
        bidi(fw, at)
        yield text


def test_a_right_to_left_album_is_clipped_as_one_run_without_letter_spacing(fw, word):
    canvas = Canvas(fw)
    fw.mock('canvas_measure_text', lambda c, s, n, *_: n * 9.6)
    draw = fw.fn('navigation__draw_spaced', C.c_int, C.c_void_p, C.c_void_p, *([C.c_int] * 5))
    for limit in (0, 20, 80):
        canvas.texts.clear()
        canvas.clips.clear()
        assert draw(canvas.at, wide(word), 10, 20, 14, TEXT, limit) == 38 + TRACK
        assert canvas.texts == ([(word[::-1], 10, 20, TEXT)] if limit else [])
        assert canvas.clips == ([(10, 20, limit, 28), canvas.clip] if limit else [])


def test_a_right_to_left_lyric_lights_from_the_right_on_its_shaped_width(fw, word):
    page = lit_page(fw, f'[00:01.00]<00:01.00>{word}\n'.encode(), [(1, word)])
    fw.mock('canvas_measure_text', lambda c, s, n, *_: 32.0)
    dim, lit = rgba(O['LYRIC_DIM']), rgba(O['LYRIC_LIT'])
    edge = 375 - X - 17  # half the 32 px visual copy plus its two bold passes
    for ms, expected in [(1000, [(0, 375, dim)]), (1400, [(0, edge, dim), (edge, 375, lit)]), (1800, [(0, 375, lit)])]:
        assert page.line(ms) == 0
        inks, restore = page.paint(0)
        assert [(c[0], c[0] + c[2], ink) for c, ink, _ in inks] == expected
        for _, _, draws in inks:
            assert [(s, x) for s, x, y in draws] == [(word[::-1], 375 - X - 34 + i) for i in range(3)]
        assert restore == (page.base, TEXT)


MODEL, CANVAS = 0x1230, 0x4560
# Capitals are Hebrew letters and ^ a vowel mark, so a line reads here in the order it is on screen.
RTL = str.maketrans('ABC^', '\u05d0\u05d1\u05d2\u05b8')


def caret_width(fw):
    return fw.fn('edit_caret_width', C.c_uint, C.c_void_p, C.c_void_p, C.c_uint, C.c_uint, C.c_void_p)


def left_of_cursor(fw, text, drawn, places, levels):
    """What is drawn to the left of the text cursor at each of its stops, from before the first character to after the
    last. FriBidi answers with the line as drawn, each character's place in it and its level (odd is right to left)."""
    asked, left = [], []

    def log2vis(s, n, direction, visual, place, _):
        asked.append((C.wstring_at(s, n), C.c_uint.from_address(direction).value))
        C.memmove(visual, wide(drawn), 4 * n)
        C.memmove(place, (C.c_int * n)(*places), 4 * n)
        C.memmove(place + 4 * n, bytes(levels), n)  # right after the places: a seventh argument, past a stub's six
        return 1

    def measure(model, s, mask, at, canvas, _):
        assert (model, mask, canvas) == (MODEL, 0, CANVAS)
        left.append(C.wstring_at(s, at))
        return 11 * at

    fw.mock('fribidi_log2vis', log2vis)
    fw.mock('text_edit_width', measure)
    width, stops = caret_width(fw), range(len(text) + 1)
    assert [width(MODEL, wide(text), 0, at, CANVAS) for at in stops] == [11 * len(s) for s in left]
    assert asked == [(text, 0x40)] * len(stops)  # 0x40: the direction is the text's own, as for the paint
    return left


def test_the_text_cursor_goes_left_along_the_joined_arabic_letters(fw):
    drawn = '\ufe96\ufef4\ufe91'  # teh's final form, yeh's medial and beh's initial
    assert left_of_cursor(fw, '\u0628\u064a\u062a', drawn, (2, 1, 0), (1, 1, 1)) == [drawn, drawn[:2], drawn[:1], '']


@pytest.mark.parametrize('text, drawn, places, levels, left', [
    # A letter's marks are drawn after it: the cursor goes round them all, and never between them.
    ('A^^B^', 'B^A^^', (2, 3, 4, 0, 1), (1, 1, 1, 1, 1), ['B^A^^', 'B^', 'B^', 'B^', '', '']),
    # Hebrew within Latin: a letter's own left edge, though the one before it is drawn on its left.
    ('xA yBC', 'xA yCB', (0, 1, 2, 3, 5, 4), (0, 1, 0, 0, 1, 1), ['', 'x', 'x', 'xA ', 'xA y', 'xA yC', 'xA y']),
    # A number still goes to the right, after a word and before one.
    ('AB 12', '12 BA', (4, 3, 2, 0, 1), (1, 1, 1, 2, 2), ['12 BA', '12 B', '12 ', '12', '1', '12']),
    ('12 A', 'A 12', (2, 3, 1, 0), (2, 2, 1, 1), ['A ', 'A 1', 'A 12', 'A', '']),
])
def test_the_text_cursor_stands_past_the_last_character_in_its_own_direction(fw, text, drawn, places, levels, left):
    assert left_of_cursor(fw, text.translate(RTL), drawn.translate(RTL), places, levels) == [s.translate(RTL) for s in left]


@pytest.mark.parametrize('text, mask', [('', 0), ('xy', 0), ('AB', ord('*'))])
def test_a_line_with_no_right_to_left_letter_to_show_keeps_stocks_text_cursor(fw, text, mask):
    fw.mock('text_edit_width', lambda *_: 33)
    line, width = wide(text.translate(RTL)), caret_width(fw)
    stops = range(len(text) + 1)
    assert [width(MODEL, line, mask, at, CANVAS) for at in stops] == [33] * len(stops)
    assert [args[:5] for _, args in fw.calls('text_edit_width')] == [
        (MODEL, C.addressof(line), mask, at, CANVAS) for at in stops]
    assert not fw.calls('fribidi_log2vis')
