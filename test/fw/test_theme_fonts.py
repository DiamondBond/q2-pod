"""patch/theme_fonts.c and script.c's glyph hook, level 3: a picked theme's regular.ttf and bold.ttf, read once the
failed-start guard passes and only while the pick's copy runs, each mapped read-only within its cap and checked whole,
then drawn for the faces stock and the painters ask by name where the face has the character; and card_theme.c's guard,
which counts a pick that states nothing but its fonts."""
import ctypes as C
import struct

import pytest

from test_card_theme import DST, INDEX, PICK, TRY, card, ct, ct_fields, parse, start, theme_file  # noqa: F401 (fixtures)
from test_language import TABLES, font, sfnt
from test_nav_paint import world  # noqa: F401 (a fixture)

REGULAR, BOLD = PICK + '.regular.ttf', PICK + '.bold.ttf'
CAP = 128 << 10  # CT_FILE_MAX
STB_INFO = 0x3c  # offsets.inc: font_stb_t's stbtt_fontinfo
FACES = theme_file(b'name Faces', b'base compact')  # nothing but its fonts: no colour, battery, caps or rule
REGULAR_TTF, BOLD_TTF = sfnt(), sfnt() + b'bold'  # whole, and told apart by their length


def spanning(ascent, descent):
    """sfnt() with hhea's ascent and descent as given (TABLES' third table)."""
    d = bytearray(sfnt())
    struct.pack_into('>hh', d, struct.unpack_from('>I', d, 12 + 2 * 16 + 8)[0] + 4, ascent, descent)
    return bytes(d)


class Faces:
    """The copies mapped (fileno the stream, mmap its bytes, munmap kept), stb's faces made of them (font_stb_create:
    a font named as it is asked, get_glyph recording (face, character)), and the characters each face has
    (stbtt_FindGlyphIndex on its stbtt_fontinfo)."""
    def __init__(self, fw, card, has=None, stb=True):
        self.card, self.got, self.made, self.maps, self.unmapped, self.keep = card, [], [], [], [], {}
        self.has = has if has is not None else {'regular.ttf': 'AB', 'bold.ttf': 'AC'}
        self.faces = {}
        fw.mock('fw_fileno', lambda f, *_: f)
        fw.mock('fw_mmap', self.map)
        fw.mock('fw_munmap', lambda at, n, *_: self.unmapped.append(self.keep[at][0]) or 0)
        fw.mock('font_stb_create', self.create if stb else lambda *_: 0)
        fw.mock('stbtt_FindGlyphIndex', self.find)
        self.glyph = fw.fn('ringnav_font_glyph', C.c_int, C.c_void_p, C.c_uint, C.c_uint, C.c_void_p)
        self.asked = {n: font(self.got, n) for n in ('default', 'bold', 'classic-light', 'other')}

    def map(self, at, n, prot, flags, fd, *_):
        path = self.card.open[fd][0]
        buf = C.create_string_buffer(self.card.files[path][:n], n)
        self.keep[C.addressof(buf)] = (path, buf)
        self.maps.append((path, n, prot, flags))
        return C.addressof(buf)

    def create(self, name, data, *_):
        path = self.keep[data][0]
        tag = 'regular.ttf' if path == REGULAR else 'bold.ttf'
        self.made.append((C.string_at(name), path))
        self.faces[tag] = font(self.got, tag)
        return C.addressof(self.faces[tag])

    def find(self, info, c, *_):
        tag = next((t for t, f in self.faces.items() if C.addressof(f) + STB_INFO == info), None)
        return 7 if tag and chr(c) in self.has[tag] else 0

    def draw(self, asked, c):
        """Whose get_glyph drew c asked in face asked: the theme's regular.ttf or bold.ttf, or the asked face."""
        before = len(self.got)
        assert self.glyph(C.addressof(self.asked[asked]), ord(c), 20, C.create_string_buffer(32)) == 0
        return self.got[before][0]


def picked(fw, card, *copies, theme='compact', **kw):
    """A start with the pick FACES running on its base and the copies named (REGULAR, BOLD), its count kept."""
    card.files.update({PICK: FACES} | {c: {REGULAR: REGULAR_TTF, BOLD: BOLD_TTF}[c] for c in copies})
    faces = Faces(fw, card, **kw)
    start(fw, THEME=INDEX[theme], THEME_ID='faces')
    return faces


def opened(fw):
    return [C.string_at(c[1][0]).decode() for c in fw.calls('fw_fopen')]


def test_each_face_draws_what_it_has_for_the_faces_asked(fw, card, ct):
    f = picked(fw, card, REGULAR, BOLD)
    assert ct('store', C.c_int).value == 1 and card.files[TRY] == b'1'  # a pick with only its fonts is counted
    assert f.made == [(b'q2-theme', REGULAR), (b'q2-theme', BOLD)]
    assert [m[:2] for m in f.maps] == [(REGULAR, len(REGULAR_TTF)), (BOLD, len(BOLD_TTF))] and not f.unmapped
    assert {m[2:] for m in f.maps} == {(1, 2)}  # PROT_READ, MAP_PRIVATE: file-backed, no heap
    assert [f.draw('default', c) for c in 'ABC'] == ['regular.ttf', 'regular.ttf', 'default']
    assert [f.draw('bold', c) for c in 'ABC'] == ['bold.ttf', 'bold', 'bold.ttf']  # B: bold.ttf lacks it, the way it went
    assert [f.draw('classic-light', c) for c in 'AC'] == ['bold.ttf', 'bold.ttf']
    assert f.draw('other', 'A') == 'other'  # a face no theme face stands in for
    f.has['bold.ttf'] += '中Ж'  # bold.ttf's and classic-light.ttf's cuts lack them: the theme's face first
    assert f.draw('bold', '中') == 'bold.ttf' and f.draw('classic-light', 'Ж') == 'bold.ttf'
    assert f.glyph(None, 65, 20, C.create_string_buffer(32)) == 0x10  # no font: stock's bad params


@pytest.mark.parametrize('copies, drawn', [
    ((REGULAR,), ['regular.ttf'] * 3),  # FORMAT.md: a theme with only regular.ttf draws all its text in it
    ((BOLD,), ['default', 'bold.ttf', 'bold.ttf']),
    ((), ['default', 'bold', 'classic-light'])])
def test_a_theme_with_one_face_or_none(fw, card, copies, drawn):
    f = picked(fw, card, *copies, has={'regular.ttf': 'A', 'bold.ttf': 'A'})
    assert [p for _, p in f.made] == list(copies)
    assert [f.draw(n, 'A') for n in ('default', 'bold', 'classic-light')] == drawn


def test_a_packs_and_a_cjk_character_go_the_way_they_went(fw, card):
    """The pack's font is asked first for its scripts; a CJK character the face lacks goes to stock's face."""
    f = picked(fw, card, REGULAR, has={'regular.ttf': 'Aا'})
    pack = font(f.got, 'pack')
    card.files['/mnt/data/q2-font.ttf'] = sfnt()
    fw.mock('font_stb_create', lambda *_: C.addressof(pack))
    fw.mock('font_manager', lambda *_: 0x1234)
    fw.mock('font_manager_get_font', lambda *_: C.addressof(f.asked['default']))
    assert f.draw('default', 'ا') == 'pack' and f.draw('default', '中') == 'default'


@pytest.mark.parametrize('keyboard', ['kb_default_t9', 'kb_kana'])
def test_the_keyboard_and_the_box_typed_into_draw_in_the_asked_face(fw, card, st, world, keyboard):
    """Capitals show as capitals: a key, the candidates and an edit as each paints, and text measured between paints
    while a keyboard is in front (stock lays an edit out with each letter typed), draw in the face asked; the rest of
    the dialog, the keyboard window's own paint and text between paints with no keyboard in front, in the theme's."""
    f = picked(fw, card, REGULAR, BOLD)
    paint_w = st('paint_w', C.c_void_p)
    dialog = world.window('kbwifipass_dialog', 'dialog')
    edit, title = world.add(dialog, 'edit_passwd', 'edit'), world.add(dialog, 'label_title', 'label')
    kb = world.window(keyboard, 'keyboard')
    key = world.add(world.add(world.add(world.add(kb, 'panel', 'pages'), 'upper', 'view'), 'row', 'view'), 'A', 'button')
    candidate = world.add(world.add(kb, 'candidates', 'candidates'), None, 'button')
    def drawn(w):
        paint_w.value = w
        return [f.draw(n, 'A') for n in ('default', 'bold')]
    assert drawn(key) == drawn(candidate) == drawn(edit) == drawn(None) == drawn(world.wm) == ['default', 'bold']
    assert drawn(title) == drawn(kb) == ['regular.ttf', 'bold.ttf']
    world.top = dialog  # the keyboard gone
    assert drawn(None) == ['regular.ttf', 'bold.ttf'] and drawn(edit) == ['default', 'bold']


@pytest.mark.hostile('script.c:face_file')
@pytest.mark.parametrize('data, mapped', [
    (sfnt() + bytes(CAP + 1 - len(sfnt())), False),  # a byte past its cap: never mapped
    (b'', False), (sfnt()[:20], True), (sfnt()[:14], True), (sfnt(b'ttcf'), True), (sfnt(b'OTTO'), True),
    (b'<html>' + bytes(200), True),
    (sfnt(tables=[t for t in TABLES if t[0] != 'glyf']), True),  # no glyf: a CFF face
    (spanning(1, 0), True), (spanning(0, 0), True), (spanning(200, -55), True)])  # ascent - descent under 256 units
def test_a_copy_past_its_cap_empty_cut_short_or_malformed_is_no_face(fw, card, data, mapped):
    card.files.update({PICK: FACES, REGULAR: data})
    f = Faces(fw, card)
    start(fw, THEME=INDEX['compact'], THEME_ID='faces')
    assert f.made == [] and f.draw('default', 'A') == 'default'
    assert [m[0] for m in f.maps] == f.unmapped == ([REGULAR] if mapped else [])


@pytest.mark.hostile('script.c:face_file')
def test_a_face_stb_cant_make_is_unmapped_and_one_at_its_cap_is_taken(fw, card):
    f = picked(fw, card, REGULAR, stb=False)
    assert f.unmapped == [REGULAR] and f.draw('default', 'A') == 'default'
    card.files[REGULAR] = sfnt() + bytes(CAP - len(sfnt()))
    f = Faces(fw, card)
    fw.fn('card_theme_load', None)()
    assert [m[:2] for m in f.maps] == [(REGULAR, CAP)] and f.draw('default', 'A') == 'regular.ttf'


@pytest.mark.hostile('script.c:face_file')
def test_a_face_whose_ascent_and_descent_span_256_units_is_taken(fw, card):
    card.files.update({PICK: FACES, REGULAR: spanning(200, -56)})
    f = Faces(fw, card)
    start(fw, THEME=INDEX['compact'], THEME_ID='faces')
    assert f.draw('default', 'A') == 'regular.ttf'


@pytest.mark.parametrize('theme', ['classic-light', 'classic-modern'])
def test_classic_and_classic_modern_never_read_a_face(fw, card, ct, theme):
    """The pick's base is not THEME: the pick goes, and no copy is opened."""
    f = picked(fw, card, REGULAR, BOLD, theme=theme)
    assert ct('store', C.c_int).value == 0 and not {REGULAR, BOLD} & set(opened(fw)) and f.maps == []
    assert [f.draw(n, 'A') for n in ('default', 'bold', 'classic-light')] == ['default', 'bold', 'classic-light']


def test_copies_with_no_pick_are_never_read(fw, card):
    """A power cut among a pick's moves can leave copies on /mnt/data with no pick: the Studio's copy runs, faceless."""
    card.files.update({DST: theme_file(b'accent #c04a8a', b'color bg #101820'), REGULAR: REGULAR_TTF, BOLD: BOLD_TTF})
    f = Faces(fw, card)
    start(fw, THEME=INDEX['compact'], THEME_ID='faces')
    assert card.files[TRY] == b'1' and not {REGULAR, BOLD} & set(opened(fw)) and f.draw('default', 'A') == 'default'


def test_the_faces_load_after_the_count_is_written(fw, card):
    picked(fw, card, REGULAR)
    files = opened(fw)
    assert files.index(TRY + '.tmp') < files.index(REGULAR)


@pytest.mark.parametrize('count', [b'2', 'unwritable'])
def test_a_pick_set_aside_or_whose_count_cant_be_kept_reads_no_face(fw, card, ct, count):
    if count == 'unwritable':
        card.fail_rename = True
    else:
        card.files[TRY] = count
    f = picked(fw, card, REGULAR, BOLD)
    assert ct('store', C.c_int).value == 0 and f.maps == [] and f.draw('default', 'A') == 'default'
    assert (PICK in card.files) == (count == 'unwritable')


def test_the_parse_drops_the_faces(fw, card):
    """drop(), which every parse starts with: no face is left from a start before."""
    f = picked(fw, card, REGULAR)
    assert f.draw('default', 'A') == 'regular.ttf'
    parse(fw, FACES)
    assert f.draw('default', 'A') == 'default'
