"""What a card theme leaves behind: nothing, once it is set aside after two starts that never finished, nor of a pair's partner,
which gives only its colours (docs/internals.md, card themes); and which lines alone make a file count its starts."""
import ctypes as C

import pytest

import host
from conftest import O
from test_card_rules import MINIMAL as LEFT
from test_card_rules import page, rules  # noqa: F401 (page: a fixture)
from test_card_theme import BAD, DARK, DST, INDEX, LIGHT, PAIR, PICK, TRY, card, paper_ink, scheme_at, start, theme_file  # noqa: F401 (fixtures)
from test_lyrics import Page, published
from test_nav_playing import MODERN, State, st, theme, ui  # noqa: F401 (st, ui: fixtures)

EXTRAS = (b'list mark none', b'backdrop menus', b'switch stock', b'panel tile #98989d', b'fade 120', b'cover spin')
NONE = (0, 0, 0, 0x777777, 0, 0)


@pytest.fixture(scope='module')
def motion_at(library):
    return host.offsets(library.parent/'theme_motion.o', 'tm')['l'], host.offsets(library.parent/'theme_pictures.o', 'tp')['spin']


@pytest.fixture
def extras(fw, motion_at):
    """What EXTRAS set, in their order: the arrows gone, the menus' backdrop, stock's switch, the panel's tile (0x777777
    when the theme gives none), the fade's ms and the cover's turn."""
    fade, spin = motion_at
    def read():
        return (*(fw.fn(f'card_theme_{name}', C.c_int)() for name in ('no_arrows', 'menu_backdrop', 'stock_switch')),
                fw.fn('panel_color', C.c_uint, C.c_int, C.c_uint)(1, 0x777777),
                C.c_ushort.from_address(C.addressof(fw.var('theme_motion__tm', C.c_char)) + fade).value,
                C.c_int.from_address(C.addressof(fw.var('theme_pictures__tp', C.c_char)) + spin).value)
    return read


@pytest.mark.parametrize('failed, left', [(b'1', (1, 1, 1, 0x98989d, 120, 33)), (b'2', NONE)])
def test_a_theme_set_aside_after_two_failed_starts_leaves_nothing_of_itself(fw, card, extras, failed, left):  # noqa: F811
    card.files.update({DST: theme_file(b'accent #336699', *EXTRAS), TRY: failed})
    start(fw, THEME=INDEX['compact'])
    assert (BAD in card.files) == (failed == b'2') and extras() == left


def test_a_pairs_partner_gives_its_colours_and_none_of_its_layout(fw, card, extras):  # noqa: F811
    card.files[PICK] = LIGHT
    card.files[PAIR] = DARK.replace(b'end\n', b'\n'.join((*EXTRAS, b'end\n')))
    start(fw, THEME=INDEX['compact'], THEME_ID='slate', LIGHT=1)
    assert fw.fn('card_theme_on', C.c_int)() and extras() == NONE


def test_a_pair_set_aside_stays_away_when_light_mode_changes(fw, card, st, scheme_at):  # noqa: F811
    """Its partner's colours were read before the start was found to be the third: Light Mode must not bring them back."""
    card.files.update({PICK: LIGHT, PAIR: DARK, TRY: b'2'})
    start(fw, THEME=INDEX['compact'], THEME_ID='slate', LIGHT=1)
    st.light = 0
    fw.fn('card_theme_light', None)()
    fw.fn('accent', C.c_int)()
    assert PICK not in card.files and paper_ink(fw, scheme_at) not in ((0x121212, 0xedeeff), (0xf4ecd8, 0x112233))


@pytest.mark.parametrize('line', [b'list mark none', b'playing lock centred', b'icon #ffcc88', b'icon mono', b'home mark dot', b'home mark none'])
def test_a_line_that_shows_makes_the_file_count_its_starts(fw, card, line):  # noqa: F811
    """Such a file changes what a start draws, so one that never finishes is set aside after two like any other."""
    card.files[DST] = theme_file(line)
    start(fw, THEME=INDEX['compact'])
    assert card.files[TRY] == b'1' and fw.fn('card_theme_on', C.c_int)() == 1


@pytest.mark.parametrize('layout, rule', [(1, b'playing lock centred'), (2, b'playing icons keep')])
@pytest.mark.parametrize('name', ['img_cover', 'scrlabel_artist'])
def test_hide_works_on_centred_for_a_theme_made_for_it(page, layout, rule, name):  # noqa: F811
    p = page(rule, b'hide ' + name.encode(), t=LEFT, NPCENTRED=layout)
    assert not p.ui.shown[p.w[name]] and p.calls('widget_set_sensitive', name) == [0]


@pytest.mark.parametrize('line, x', [((), O['LYRIC_X']), ((b'move scroll_lrc 12 7', b'size scroll_lrc 300 150'), 0)])
def test_a_line_starts_at_the_left_of_the_theme_s_own_lyrics_box(fw, card, scratch, line, x):  # noqa: F811
    card.files[DST] = rules(*line)
    theme(fw, State(fw, scratch), MODERN)
    published(fw, b'[00:01.00]one two\n')
    page = Page(fw, [(1, 'one two')])
    page.rows()
    inks, _ = page.paint(0)
    assert inks and min(at for _, _, drawn in inks for _, at, _ in drawn) == x
