"""Crossfeed (docs/internals.md#crossfeed): its level file and its filter, on the output headset.c's
headset_headphones names (test_headset.py): Bluetooth, or a headphone jack that is plugged in and not Line Out; never
the USB DAC."""
import ctypes as C

import pytest

from conftest import Config, POD, c_enum, pod_value
from test_crossfade import Shared
from test_headset import BLUETOOTH, HEADPHONE, USB, Player
from test_nav_painters import MINIMAL, click, playset, row, settings_page, value


PRO_DEFAULT = (1 << 11) | (1 << 9) | 256 | (11 << 3) | 4  # Pro, Low, Smart, 150%, Surround
SPATIAL_DEFAULT = (2 << 11) | (1 << 9) | 256 | (18 << 3) | 4  # DSE X, Low, Smart, 115%
FIELD_DEFAULT = (3 << 11) | (1 << 9) | 256 | (18 << 3) | 4
STUDIO_DEFAULT = (4 << 11) | (1 << 9) | 256 | (18 << 3) | 4


def mix(fw):
    return tuple(pod_value(fw, k) for k in ('POD_WIDTH', 'POD_WIDTH_MODE', 'POD_DYNAMICS'))


@pytest.mark.parametrize('settings, expected', [
    ({}, (10, 1, 1)),  # no previous choices
    ({'DSEXROOM': 0}, (17, 1, 1)),
    ({'DSEXROOM': 2}, (17, 1, 1)),
    ({'DSEXROOM': 2, 'STEREOWIDTH': 8}, (17, 1, 1)),
    ({'DSEXROOM': 2, 'DSESPDSP': 115}, (10, 1, 2)),
    ({'DSEXROOM': 3, 'STEREOWIDTH': 8}, (17, 1, 1)),
    ({'DSEXROOM': 3, 'DSEFDSP': 115}, (10, 1, 2)),
    ({'DSEXROOM': 4, 'DSEFDSP': 115}, (17, 1, 1)),
    ({'DSEXROOM': 4, 'DSESTDSP': 115}, (10, 1, 2)),
    ({'DSEXDSP': 126}, (10, 1, 1)),  # out of range
    ({'DSEXDSP': 0}, (0, 0, 0)),  # 50%, Off, Off
    ({'DSEXDSP': 5, 'STEREOWIDTH': 9}, (5, 0, 0)),  # deliberately neutral
    ({'DSE1DSP': 125, 'DSEXROOM': 0}, (20, 1, 2)),
    ({'DSEXDSP': 80, 'SURROUND': 2, 'CROSSFEED': 1}, (5, 0, 0)),
    ({'DSEXDSP': 80, 'SURROUND': 2, 'CROSSFEED': 0}, (17, 1, 1)),
    ({'STEREOWIDTH': 5, 'WIDTHMODE': 0, 'DYNAMICS': 0}, (5, 0, 0)),  # upgrade
])
def test_boot_recalls_the_active_mix_without_writing(fw, settings, expected):
    Config(fw, **{'SURROUND': 1, **settings})
    assert mix(fw) == expected and not fw.calls('write_int_config')


def test_room_edits_and_the_original_playback_choices_are_independent(fw):
    Config(fw, STEREOWIDTH=6, DYNAMICS=2)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_SURROUND']) and shared['/tmp/q2crossfeed'] == PRO_DEFAULT
    assert step(POD['POD_WIDTH_MODE']) and step(POD['POD_DYNAMICS'])
    fw.fn('width_preview', None, C.c_int)(8)
    assert fw.fn('width_save', C.c_int)() and mix(fw) == (8, 0, 2)
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == SPATIAL_DEFAULT
    assert step(POD['POD_DYNAMICS']) and mix(fw) == (17, 1, 2)
    assert step(POD['POD_WIDTH_MODE']) and mix(fw) == (17, 0, 2)
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == FIELD_DEFAULT
    assert step(POD['POD_DYNAMICS']) and mix(fw) == (17, 1, 2)
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == STUDIO_DEFAULT
    assert step(POD['POD_DYNAMICS']) and mix(fw) == (17, 1, 2)
    assert step(POD['POD_ROOM']) and mix(fw) == (17, 1, 1)  # first visit to 1.0
    assert step(POD['POD_DYNAMICS']) and mix(fw) == (17, 1, 2)
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == PRO_DEFAULT
    assert step(POD['POD_WIDTH_MODE']) and mix(fw) == (10, 0, 1)
    assert step(POD['POD_SURROUND']) and mix(fw) == (6, 0, 2)
    assert step(POD['POD_WIDTH_MODE']) and step(POD['POD_SURROUND'])
    assert mix(fw) == (10, 1, 1)
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == SPATIAL_DEFAULT
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == FIELD_DEFAULT
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == STUDIO_DEFAULT
    assert step(POD['POD_ROOM']) and mix(fw) == (17, 1, 2)
    assert step(POD['POD_SURROUND']) and mix(fw) == (6, 1, 2)


@pytest.mark.parametrize('left, level', [(0, None), (1, 0)])
def test_a_level_an_earlier_demo_left_is_written_over(fw, left, level):
    """demo restarts with hciplayer, /tmp stays: Crossfeed off, its file there is made again as 0, and none is made."""
    Config(fw)
    shared = Shared(fw)
    fw.mock('fw_access', lambda path, *_: 0 if left and C.string_at(path) == b'/tmp/q2crossfeed' else -1)
    fw.fn('crossfeed_sync', None)()
    made = shared.files.get('/tmp/q2crossfeed')
    assert (None if made is None else made.value) == level


def test_crossfeed_follows_the_output_with_eq_per_output_off_too(fw):
    """headset_eq_poll, the half-second output poll: the level is in the file while Bluetooth plays, 0 on USB."""
    player, shared, way = Player(fw), Shared(fw), [BLUETOOTH]
    Config(fw, EQOUTPUT=b'0', CROSSFEED=b'2')
    fw.mock('mclGetOutputWay', lambda *_: way[0])
    chained, levels = fw.var('peq_chained', C.c_int), []
    chained.value = 0
    for way[0] in (BLUETOOTH, USB, BLUETOOTH):
        player.now += 500
        fw.fn('headset_eq_poll', None)()
        levels.append(shared.files['/tmp/q2crossfeed'].value)
        assert chained.value == 1  # the EQ is off: Crossfeed alone puts the filter in the chain
    assert levels == [2, 0, 2]


@pytest.mark.parametrize('level, mode, heard', [(2, 1, 4 | 1 << 11), (2, 2, 2), (0, 2, 4 | 1 << 11), (0, 0, 0)])
def test_width_follows_all_outputs_and_only_the_active_headphone_effect_follows_bluetooth(fw, level, mode, heard):
    player, shared, way = Player(fw), Shared(fw), [BLUETOOTH]
    Config(fw, EQOUTPUT=b'0', CROSSFEED=str(level).encode(), SURROUND=str(mode).encode(), STEREOWIDTH=b'7')
    fw.mock('mclGetOutputWay', lambda *_: way[0])
    for way[0] in (BLUETOOTH, USB, BLUETOOTH):
        player.now += 500
        fw.fn('headset_eq_poll', None)()
        assert shared['/tmp/q2crossfeed'] == (8 << 3) | (heard if way[0] == BLUETOOTH else 0)
        assert fw.var('peq_chained', C.c_int).value == 1


@pytest.mark.parametrize('choice', [0, 1, 2, 3, 4])
def test_smart_width_and_dynamics_stay_on_when_surround_leaves_the_jack(fw, choice):
    player, shared, way = Player(fw), Shared(fw), [HEADPHONE]
    Config(fw, STEREOWIDTH=b'16', WIDTHMODE=b'1', DYNAMICS=b'2', SURROUND=b'1', DSEXROOM=str(choice).encode(),
           DSESPDSP=b'121', DSEFDSP=b'121', DSESTDSP=b'121')
    fw.var('g_po_status', C.c_ubyte).value = 1
    fw.mock('mclGetOutputWay', lambda *_: way[0])
    active = 4 | choice << 11
    for way[0], line, room in [(HEADPHONE, 0, active), (HEADPHONE, 1, 0), (USB, 0, 0), (BLUETOOTH, 0, active)]:
        fw.var('g_output_way', C.c_ubyte).value = line
        player.now += 500
        fw.fn('headset_eq_poll', None)()
        assert shared['/tmp/q2crossfeed'] == (2 << 9) | 256 | (17 << 3) | room


def test_a_refused_room_change_keeps_the_live_mix_and_a_retry_updates_the_same_word(fw):
    shared = Shared(fw)
    Config(fw, SURROUND=b'1', DSEXROOM=b'0', STEREOWIDTH=b'16', WIDTHMODE=b'1', DYNAMICS=b'2')
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    fw.fn('crossfeed_sync', None)()
    mapped = shared.files['/tmp/q2crossfeed']
    classic = (2 << 9) | 256 | (17 << 3) | 4
    assert mapped.value == classic
    step = fw.fn('channel_step', C.c_int, C.c_int)
    for failed in (b'DSE1DSP', b'DSEXDSP', b'DSEXROOM'):
        fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == failed))
        assert not step(POD['POD_ROOM'])
        assert pod_value(fw, 'POD_ROOM') == 0 and mapped.value == classic
    fw.mock('write_int_config', lambda *_: 0)
    assert step(POD['POD_ROOM']) and mapped.value == PRO_DEFAULT
    fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == b'DSESPDSP'))
    assert not step(POD['POD_ROOM']) and mapped.value == PRO_DEFAULT
    fw.mock('write_int_config', lambda *_: 0)
    assert step(POD['POD_ROOM']) and mapped.value == SPATIAL_DEFAULT
    fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == b'DSEFDSP'))
    assert not step(POD['POD_ROOM']) and mapped.value == SPATIAL_DEFAULT
    fw.mock('write_int_config', lambda *_: 0)
    assert step(POD['POD_ROOM']) and mapped.value == FIELD_DEFAULT
    fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == b'DSESTDSP'))
    assert not step(POD['POD_ROOM']) and mapped.value == FIELD_DEFAULT
    fw.mock('write_int_config', lambda *_: 0)
    assert step(POD['POD_ROOM']) and mapped.value == STUDIO_DEFAULT
    assert step(POD['POD_ROOM']) and mapped.value == classic


def test_the_room_follows_surround_through_a_crossfeed_pause_without_losing_the_choice(fw):
    ui, win, view, settings, _ = settings_page(fw, MINIMAL, 'playset_page', 'scroll_view_playset',
                                              CROSSFEED=b'3', SURROUND=b'1', DSEXROOM=b'0', STEREOWIDTH=b'6')
    playset(fw, ui, view)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    fw.var('settings__playset_sub', C.c_int).value = c_enum('PLAY_MAIN')['PLAY_CHANNELS']
    fw.fn('ringnav_audioset', C.c_int, C.c_void_p, C.c_void_p)(win.addr, None)
    room = row(ui, view, 'Listening Room')
    assert room.visible and value(ui, room) == 'DSE 1.0'
    click(ui, room)
    mapped = shared.files['/tmp/q2crossfeed']
    width = 7 << 3
    assert value(ui, room) == 'DSE Pro' and mapped.value == PRO_DEFAULT
    assert row(ui, view, 'Stereo Width: 150%')
    feed = row(ui, view, 'Crossfeed: Paused')
    click(ui, feed)
    assert not room.visible and mapped.value == width | 3
    click(ui, feed)
    assert room.visible and value(ui, room) == 'DSE Pro' and mapped.value == PRO_DEFAULT
    assert settings.written == [('DSE1DSP', 6), ('DSEXDSP', 73), ('DSEXROOM', 1), ('SURROUND', 2), ('CROSSFEED', 0)]
    click(ui, row(ui, view, 'Smart Width: On'))
    click(ui, row(ui, view, 'Dynamics: Low'))
    assert mapped.value == (11 << 3) | (2 << 9) | 4 | (1 << 11)
    click(ui, room)
    assert value(ui, room) == 'DSE X' and mapped.value == SPATIAL_DEFAULT
    assert row(ui, view, 'Stereo Width: 115%') and row(ui, view, 'Dynamics: Low')
    assert row(ui, view, 'Smart Width: On')
    click(ui, row(ui, view, 'Realistic Surround: On'))
    assert not room.visible and mapped.value == width and row(ui, view, 'Stereo Width: 110%')


@pytest.mark.parametrize('width, dynamics, word', [(5, 0, 0), (5, 1, 512), (4, 0, 5 << 3), (5, 3, 0)])
def test_smart_at_or_below_100_percent_needs_no_mode_bit(fw, width, dynamics, word):
    shared = Shared(fw)
    Config(fw, STEREOWIDTH=str(width).encode(), WIDTHMODE=b'1', DYNAMICS=str(dynamics).encode())
    fw.fn('crossfeed_sync', None)()
    assert shared['/tmp/q2crossfeed'] == word
    assert bool(fw.var('peq_chained', C.c_int).value) == bool(word)


@pytest.mark.parametrize('setting, way', [(b'0', BLUETOOTH), (b'2', USB)], ids=['off', 'a level on the usb dac'])
def test_no_level_puts_no_filter_in(fw, setting, way):
    """Crossfeed's own call for the filter is made only while a level is on: Off, or a level on an output it doesn't
    follow, puts nothing in with the EQ off, though something plays."""
    player = Player(fw)
    Shared(fw)
    Config(fw, EQOUTPUT=b'0', CROSSFEED=setting)
    fw.mock('mclGetOutputWay', lambda *_: way)
    fw.var('g_equalizer_flag', C.c_ubyte).value = 0
    chained = fw.var('peq_chained', C.c_int)
    chained.value = 0
    player.now += 500
    fw.fn('headset_eq_poll', None)()
    assert chained.value == 0 and not fw.calls('stock_eq_trampoline')


def test_the_level_file_is_made_once_and_each_level_lands_where_hciplayer_mapped_it(fw):
    """hciplayer maps /tmp/q2crossfeed once it appears and reads it each block: the file is made whole under .tmp and
    renamed into place once, and every later level is written into the int it mapped."""
    player, shared, way = Player(fw), Shared(fw), [BLUETOOTH]
    Config(fw, EQOUTPUT=b'0', CROSSFEED=b'2')
    fw.mock('mclGetOutputWay', lambda *_: way[0])
    levels, mapped = [], None
    for way[0] in (BLUETOOTH, USB, BLUETOOTH):
        player.now += 500
        fw.fn('headset_eq_poll', None)()
        if mapped is None:
            mapped = shared.files['/tmp/q2crossfeed']  # as the file first appears
        levels.append(mapped.value)
    assert levels == [2, 0, 2] and [path for path, _ in shared.made.values()].count('/tmp/q2crossfeed.tmp') == 1 and shared.apart('/tmp/q2crossfeed')


def test_a_level_an_earlier_demo_left_is_found_by_the_file_being_there(fw):
    """The file an earlier demo left is shared_int's, made 0644: asked as the kernel answers each mode (root may read
    and write it, not run it), it is found, and with Crossfeed off made again as 0."""
    Config(fw)
    shared = Shared(fw)
    fw.mock('fw_access', lambda path, mode, *_: 0 if C.string_at(path) == b'/tmp/q2crossfeed' and not mode & 1 else -1)
    fw.fn('crossfeed_sync', None)()
    assert '/tmp/q2crossfeed' in shared.files and shared['/tmp/q2crossfeed'] == 0
