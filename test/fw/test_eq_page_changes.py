"""The EQ page and the Stereo Width page once something else has happened (docs/internals.md#3eq): the output changes or a
setting fails while an edit is open, the last file goes, the page closes from its shortcut."""
import ctypes as C

import pytest

import test_crossfade as slider
from test_peq_page import (ACTIVE, ADVANCED, EVT_DESTROY, EVT_POINTER_DOWN, EVT_POINTER_MOVE_BEFORE, EVT_POINTER_UP_BEFORE,
                           EVT_VALUE_CHANGED, HOME, OUTPUTS, SAVED, SAVES, SIMPLE, Preset, page, peak, saved, shortcut_presets,
                           simple_presets, state)


def on_file(fw, p, path):
    """The preset p's card holds at path."""
    assert p.card.files[path][:8] == b'Q2PEQ02\0'
    return Preset.from_buffer_copy(p.card.files[path], 8)


def test_an_output_change_under_the_width_list_saves_the_new_outputs_eq(fw):
    """EQ per Output: the editor shows the output that plays, and so does a preset saved from it."""
    p = page(fw, files={f'{OUTPUTS}/usb': saved(state(fw, peq=peak(fw, 2)))}, values={('Q2POD', 'EQOUTPUT'): '1'})
    output = fw.fn('eq_output', None, C.c_char_p)
    output(b'4.4mm')
    p.advanced()
    p.click('Presets', 'Save editor preset', 'Stereo Width')
    assert p.title() == 'Stereo Width'
    output(b'usb')
    p.settle()
    assert p.ui.screen == SAVES and p.ui.draft.bands[0].gain == 2
    p.click('Stereo Width', '120%', 'Save as Manual 01')
    assert on_file(fw, p, f'{SAVED}/Manual 01.peq').bands[0].gain == 2


def test_the_width_picked_leaves_the_wheel_on_its_row(fw):
    p = page(fw).advanced()
    p.click('Presets', 'Save editor preset', 'Stereo Width', '140%')
    at, count = (p.props[(p.ui.view, k)] for k in ('_ringnav_index', '_ringnav_count'))
    assert p.captions()[at] == 'Stereo Width 140%' and count == len(p.rows())  # another count, and ringnav starts at the top


def test_dragging_a_ring_after_a_failed_setting_is_an_edit_to_apply(fw):
    preset = peak(fw)
    preset.output_gain = 2
    p = page(fw, files={f'{SAVED}/Pair.peq': b'Q2PEQ02\0' + bytes(preset)}).advanced()
    fw.mock('write_int_config', lambda *_: -1)
    p.click('Presets', 'Pair.peq', 'Apply changes')
    assert 'Retry preset settings' in p.captions()
    fw.mock('write_int_config', lambda *_: 0)
    graph, x = p.ui.graph, round(fw.fn('peq_ui__graph_x', C.c_float, C.c_double)(1000))
    y = lambda db: 48 + 42 - round(db * 2.4)  # page y
    p.touch(graph, EVT_POINTER_DOWN, x, y(6))
    p.touch(graph, EVT_POINTER_MOVE_BEFORE, x, y(-5))
    p.touch(graph, EVT_POINTER_UP_BEFORE, x, y(-5))
    p.settle()
    assert 'Apply changes' in p.captions() and 'Retry preset settings' not in p.captions()
    p.click('Apply changes')
    assert p.card.state().peq.bands[0].gain == -5 and not fw.calls('mclSetGainMode')


def test_simples_presets_with_the_last_saved_file_deleted_are_the_built_in_ones(fw):
    p = page(fw, files={f'{SAVED}/Rock.peq': b'Q2PEQ02\0' + bytes(peak(fw))}).advanced()
    p.click('Presets', 'Delete a preset', 'Rock.peq', 'Delete Rock.peq? Confirm')
    assert SAVED in p.card.folders and not [f for f in p.card.files if f.startswith(SAVED)]
    p.ret(), p.ret()
    p.tab(50)
    simple_presets(p)
    assert p.title() == 'Presets' and len(p.captions()) == 8 and p.captions()[:2] == ['Pop', 'Rock']


def test_the_keyboards_ok_takes_the_name_typed(fw):
    """Stock's edit acts on it (closes the keyboard, then EVT_VALUE_CHANGED) only when its action text is done or next."""
    p = page(fw, files={f'{SAVED}/Rock.peq': b'x'}).advanced()
    props: dict[tuple[int, bytes], bytes] = {}
    fw.mock('widget_set_prop_str', lambda w, k, v, *_: props.__setitem__((w, C.string_at(k)), C.string_at(v)))
    p.click('Presets', 'Rename a preset', 'Rock.peq')
    edit = p.edit()
    p.text[edit] = 'Jazz'
    if props.get((edit, b'action_text'), b'') in (b'done', b'next'):
        p.handler(edit, EVT_VALUE_CHANGED)()
        p.settle()
    assert f'{SAVED}/Jazz.peq' in p.card.files and p.title() == 'Renamed to Jazz'


@pytest.mark.parametrize('tab', [SIMPLE, ADVANCED])
def test_the_shortcuts_presets_closed_by_a_hold_home_leave_the_tab_as_it_was(fw, tab):
    p = page(fw)
    p.ui.tab = tab
    before = p.card.files[ACTIVE]
    shortcut_presets(p)
    p.handler(p.page, EVT_DESTROY)()  # no Return first
    assert not p.ui.origin
    p.open()
    assert p.ui.tab == tab and p.ui.screen == HOME and p.card.files[ACTIVE] == before


# Playback > Channels > Stereo Width, one of the slider page's guises.
def test_stereo_widths_slider_spans_50_to_150_in_steps_of_5(fw):
    page = slider.opened(fw, 8)
    low, high, step, at = (fw.doubles(f'slider_set_{f}')[-1] for f in ('min', 'max', 'step', 'value'))
    assert (low, high, step, at) == (0, 20, 1, 10)
    for shows, label in ((low, '50%'), (at, '100%'), (at + step, '105%'), (high, '150%')):
        page.shows = int(shows)
        page.fire('slider_bootvol', slider.CHANGING)
        assert page.label() == label


def test_stereo_widths_wheel_looks_up_only_rows_that_are(fw):
    page, names = slider.opened(fw, 8), []
    find = page.lookup
    fw.mock('widget_lookup', lambda parent, name, deep, *_: names.append(name) or find(parent, name, deep))
    page.key(slider.NEXT)
    assert {C.string_at(n) for n in names} == {b'label_xfade', b'label_wheel', b'label_resumemin'}
