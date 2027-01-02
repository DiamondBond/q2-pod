"""Crossfeed (docs/internals.md#crossfeed): its level file and its filter, on the output headset.c's
headset_headphones names (test_headset.py): Bluetooth, or a headphone jack that is plugged in and not Line Out; never
the USB DAC."""
import ctypes as C
from contextlib import closing

import pytest

import host
from conftest import Config, POD, c_enum, pod_value
from test_crossfade import Shared
from test_headset import BLUETOOTH, HEADPHONE, USB, Player
from test_nav_painters import MINIMAL, click, playset, row, settings_page, value
from test_peq_page import Preset, dsp_page


FULL_RANGE = 1 << 14
AUTO_WIDTH = 256 | (31 << 3)
SPATIAL = FULL_RANGE | (3 << 11) | (3 << 9) | AUTO_WIDTH | 4
DIRECT = FULL_RANGE | (5 << 11) | (3 << 9) | AUTO_WIDTH | 4
STUDIO = (4 << 11) | AUTO_WIDTH | 4
PROTECTED = 1 << 21
STAGE = PROTECTED | FULL_RANGE | (6 << 11) | (3 << 9) | (11 << 3) | 4
LEGACY_STUDIO = FULL_RANGE | (4 << 11) | (1 << 9) | 256 | (18 << 3) | 4


def tuning(width, smart, dynamics, contrast=1):
    return width + 21 * (smart + 4 * (dynamics + 4 * contrast))


def mix(fw):
    return tuple(pod_value(fw, k) for k in ('POD_WIDTH', 'POD_WIDTH_MODE', 'POD_DYNAMICS'))


@pytest.mark.parametrize('settings, expected', [
    ({}, (17, 1, 1)),  # legacy Studio enabled without a room key
    ({'DSEXROOM': 0}, (17, 1, 1)),
    ({'DSEXROOM': 2}, (17, 1, 1)),
    ({'DSEXROOM': 2, 'STEREOWIDTH': 8}, (8, 1, 1)),
    ({'DSEXROOM': 2, 'DSESPDSP': 115}, (17, 1, 1)),
    ({'DSEXROOM': 3}, (8, 1, 1)),
    ({'DSEXROOM': 3, 'STEREOWIDTH': 21, 'DSEFDSP': 80}, (8, 1, 1)),
    ({'DSEXROOM': 3, 'STEREOWIDTH': 17}, (17, 1, 1)),
    ({'DSEXROOM': 3, 'STEREOWIDTH': 8}, (8, 1, 1)),
    ({'DSEXROOM': 3, 'DSEFDSP': 115}, (10, 1, 2)),
    ({'DSEXROOM': 4, 'DSEFDSP': 115}, (17, 1, 1)),
    ({'DSEXROOM': 4, 'DSESTDSP': 115}, (10, 1, 2)),
    ({'DSEXROOM': 5, 'DSEDIRECT': 115}, (17, 1, 1)),
    ({'DSEXROOM': 6, 'DSEDIRECT': 115}, (17, 1, 1)),
    ({'DSEXROOM': 7, 'DSEDIRECT': 115}, (10, 1, 2)),
    ({'DSEXROOM': 7, 'DSEDIRECT': 5, 'STEREOWIDTH': 6}, (6, 0, 0)),
    ({'DSESTDSP': 126}, (0, 0, 3)),  # first Dynamics Auto mix
    ({'DSESTDSP': 167}, (20, 1, 3)),
    ({'DSESTDSP': 168}, (17, 1, 1)),  # out of range
    ({'DSESTDSP': 0}, (0, 0, 0)),  # 50%, Off, Off
    ({'DSESTDSP': 5, 'STEREOWIDTH': 9}, (9, 0, 0)),  # global width wins
    ({'DSE1DSP': 125, 'DSEXROOM': 0}, (17, 1, 1)),
    ({'DSEXDSP': 81, 'DSEXROOM': 1}, (17, 1, 1)),
    ({'DSESTDSP': 80, 'SURROUND': 2, 'CROSSFEED': 1}, (5, 0, 0)),
    ({'DSESTDSP': 80, 'SURROUND': 2, 'CROSSFEED': 0}, (17, 1, 1)),
    ({'STEREOWIDTH': 5, 'WIDTHMODE': 0, 'DYNAMICS': 0}, (5, 0, 1)),  # explicitly neutral
    ({'STEREOWIDTH': 0, 'WIDTHMODE': 2}, (0, 2, 1)),  # Auto, with a saved 50%
    ({'STEREOWIDTH': 10, 'WIDTHMODE': 3}, (10, 1, 1)),  # unknown mode takes the room default
])
def test_boot_recalls_the_active_mix_without_writing(fw, settings, expected):
    Config(fw, **{'SURROUND': 1, **settings})
    assert mix(fw) == expected and not fw.calls('write_int_config')


@pytest.mark.parametrize('mode, control, mono', [(0, 'POD_SURROUND', 1), (2, 'POD_CROSSFEED', 2), (0, 'preset', 3)])
def test_starting_or_resuming_dse_turns_off_mono_and_night_listening(fw, mode, control, mono):
    Config(fw, SURROUND=mode, CROSSFEED=3, MONO=mono, SWAPLR=1, NIGHTLISTEN=2)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    fw.fn('mono_sync', None)()
    fw.fn('night_listening_sync', None)()
    channel, night = shared.files['/tmp/q2mono'], shared.files['/tmp/q2nightlisten']
    assert (channel.value, night.value) == (mono, 2)
    if control == 'preset':
        apply = fw.fn('eq_preset_output', C.c_char_p, C.POINTER(Preset))
        assert not apply(C.byref(Preset(surround=2)))
    else:
        assert fw.fn('channel_step', C.c_int, C.c_int)(POD[control])
    assert shared['/tmp/q2crossfeed'] == LEGACY_STUDIO
    assert channel.value == night.value == 0 and shared['/tmp/q2swap'] == 1
    writes = [(C.string_at(a[2]), a[0]) for _, a in fw.calls('write_int_config')]
    assert (b'MONO', 0) in writes and (b'NIGHTLISTEN', 0) in writes


def test_changing_rooms_keeps_mono_and_night_listening_if_enabled_again(fw):
    Config(fw, SURROUND=1, MONO=1, NIGHTLISTEN=1)
    assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_ROOM'])
    assert fw.fn('opt_on', C.c_int, C.c_int)(0) == pod_value(fw, 'POD_NIGHT_LISTENING') == 1


@pytest.mark.parametrize('key', [b'MONO', b'NIGHTLISTEN'])
def test_dse_stays_off_if_mono_or_night_listening_cannot_be_cleared(fw, key):
    Config(fw, SURROUND=0, MONO=1, NIGHTLISTEN=1)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == key))
    assert not fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
    assert not pod_value(fw, 'POD_SURROUND') and not shared['/tmp/q2crossfeed']


@pytest.mark.parametrize('settings, room, expected', [
    ({'WIDTHMODE': 0, 'STEREOWIDTH': 5}, 3, (5, 0, 3)),
    ({'WIDTHMODE': 1}, 3, (8, 1, 3)),
    ({'DSEXROOM': 4}, 4, (17, 2, 0)),
    ({'DSEXROOM': 7}, 5, (17, 2, 3)),
    ({}, 6, (10, 3, 3)),
    ({'DSEXROOM': 10}, 6, (10, 3, 3)),
    ({'DSEXROOM': 10, 'DSESTAGE': 1008}, 6, (10, 3, 3)),
    ({'DSEXROOM': 10, 'DSESTAGE': 0}, 6, (0, 0, 0)),
    ({'DSEXROOM': 8}, 4, (17, 2, 0)),
    ({'DSEXROOM': 9}, 4, (17, 2, 0)),
    ({'SURROUND': 0}, 4, (17, 1, 1)),
    ({'DSESTDSP': 80}, 4, (17, 1, 1)),
    ({'DSEFDSP': 93}, 4, (17, 1, 1)),
    ({'DSEXROOM': 7, 'DSEDIRECT': 93}, 5, (9, 0, 2)),
    ({'DSEXROOM': 3, 'DSESTDSP': 80}, 3, (8, 1, 1)),
])
def test_first_activation_respects_saved_controls_and_legacy_rooms(fw, settings, room, expected):
    Config(fw, **settings)
    assert pod_value(fw, 'POD_ROOM') == room and not fw.calls('write_int_config')
    assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
    assert mix(fw) == expected


@pytest.mark.parametrize('saved, failed, expected', [
    ({}, None, (10, 3, 3)),
    ({}, 'DSESTAGE', (5, 0, 0)),
    ({}, 'DSEXROOM', (5, 0, 0)),
    ({}, 'SURROUND', (5, 0, 0)),
    ({'STEREOWIDTH': 10}, 'DSEFSET', (10, 0, 0)),
    ({'STEREOWIDTH': 10}, 'DSEXROOM', (10, 0, 0)),
    ({'STEREOWIDTH': 10}, 'SURROUND', (10, 0, 0)),
])
def test_first_activation_matches_a_reboot_after_each_write_failure(fw, library, tmp_path, saved, failed, expected):
    Config(fw, **saved)
    fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k).decode() == failed))
    assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND']) == (failed is None)
    assert mix(fw) == expected
    writes = {C.string_at(a[2]).decode(): a[0] for _, a in fw.calls('write_int_config')}
    if failed:
        del writes[failed]
    with closing(host.Fw(library, tmp_path)) as reboot:
        Config(reboot, **(saved | writes))
        assert pod_value(reboot, 'POD_ROOM') == (3 if saved else 6)
        assert pod_value(reboot, 'POD_SURROUND') == pod_value(fw, 'POD_SURROUND')
        assert mix(reboot) == expected and not reboot.calls('write_int_config')
        if failed:
            assert reboot.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
            assert mix(reboot) == (10, 2 if saved else 3, 3)


@pytest.mark.parametrize('mode', [0, 2])
@pytest.mark.parametrize('room, key', [(4, 'DSESTDSP'), (3, 'DSEFDSP'), (7, 'DSEDIRECT')])
@pytest.mark.parametrize('saved, width, smart', [
    ({}, 9, 0), ({'WIDTHMODE': 1}, 9, 1), ({'STEREOWIDTH': 5}, 5, 0),
    ({'STEREOWIDTH': 6, 'WIDTHMODE': 1}, 6, 1),
    ({'STEREOWIDTH': 5, 'WIDTHMODE': 2}, 5, 2),
])
def test_first_resume_fills_only_missing_width_keys_from_the_selected_room(fw, mode, room, key, saved, width, smart):
    mixes = dict(DSESTDSP=80, DSEFDSP=80, DSEDIRECT=80)
    mixes[key] = 93  # 140%, Smart off, High
    Config(fw, SURROUND=mode, CROSSFEED=2, DSEXROOM=room, **mixes, **saved)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    ordinary = mix(fw)
    assert step(POD['POD_SURROUND']) and mix(fw) == (width, smart, 2)
    writes = {C.string_at(a[2]).decode(): a[0] for _, a in fw.calls('write_int_config')}
    assert writes == { {3: 'DSEFSET', 4: 'DSESTSET', 7: 'DSEDIRSET'}[room]: tuning(width, smart, 2), 'SURROUND': 1}
    for _ in range(4):
        assert step(POD['POD_ROOM'])
    assert mix(fw) == (width, smart, 2)
    assert step(POD['POD_SURROUND']) and mix(fw) == ordinary


@pytest.mark.parametrize('width', [None, 0, 5, 8, 17, 20])
def test_each_preset_keeps_its_own_width(fw, width):
    Config(fw, DYNAMICS=2)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_SURROUND']) and shared['/tmp/q2crossfeed'] == STAGE
    if width is not None:
        fw.fn('width_preview', None, C.c_int)(width)
        assert fw.fn('width_save', C.c_int)()
    manual = 10 if width is None else width
    protected = PROTECTED if manual in (8, 10, 17, 20) else 0
    stage = (STAGE & ~(PROTECTED | (11 << 3))) | protected | (0 if manual == 5 else (manual + 1) << 3)
    for room, values, word in [(4, (17, 2, 0), STUDIO), (3, (8, 2, 3), SPATIAL), (6, (manual, 3, 3), stage)] * 2:
        assert fw.fn('room_step', C.c_int, C.c_int)(0) and pod_value(fw, 'POD_ROOM') == room
        assert mix(fw) == values and shared['/tmp/q2crossfeed'] == word
    assert step(POD['POD_SURROUND']) and mix(fw) == (5, 0, 2)
    assert shared['/tmp/q2crossfeed'] == 2 << 9
    assert not any(C.string_at(a[2]) in (b'STEREOWIDTH', b'WIDTHMODE') for _, a in fw.calls('write_int_config'))


@pytest.mark.parametrize('existing', [False, True])
def test_ordinary_width_cannot_rewrite_a_legacy_room_or_replace_the_new_default(fw, library, tmp_path, existing):
    saved = dict(SURROUND=1, DSEXROOM=3, DSEFDSP=155, WIDTHMODE=2, STEREOWIDTH=21,
                 DSECONTRAST=1, DSEFBIAS=10) if existing else {}
    Config(fw, **saved)
    assert mix(fw) == ((8, 2, 3) if existing else (5, 0, 0))
    if existing:
        assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
    fw.fn('width_preview', None, C.c_int)(18)
    assert fw.fn('width_save', C.c_int)()
    writes = {C.string_at(a[2]).decode(): a[0] for _, a in fw.calls('write_int_config')}
    assert writes['DSEPLAIN'] == tuning(18, 0, 0)
    with closing(host.Fw(library, tmp_path)) as reboot:
        Config(reboot, **(saved | writes))
        shared = Shared(reboot)
        reboot.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
        assert mix(reboot) == (18, 0, 0)
        assert reboot.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
        assert shared['/tmp/q2crossfeed'] == (SPATIAL | (10 << 16) if existing else STAGE)


@pytest.mark.parametrize('mode', [0, 1, 2])
@pytest.mark.parametrize('smart', [0, 1, 2])
def test_presets_off_keeps_dse_controls_and_power_across_restart(fw, library, tmp_path, mode, smart):
    saved = dict(SURROUND=mode, CROSSFEED=2, DSEXROOM=3, DSEFDSP=93, DSECONTRAST=2, STEREOWIDTH=6,
                 WIDTHMODE=smart, DYNAMICS=1)
    Config(fw, **saved)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_ROOM']) and pod_value(fw, 'POD_ROOM') == 6
    assert step(POD['POD_ROOM']) and pod_value(fw, 'POD_ROOM') == 5
    assert pod_value(fw, 'POD_SURROUND') == mode
    assert mix(fw) == ((6, 2, 3) if mode == 1 else (6, smart, 1))
    width = AUTO_WIDTH if smart == 2 else (7 << 3) | (smart << 8)
    ordinary = width | (1 << 9) | 2
    assert shared['/tmp/q2crossfeed'] == (DIRECT if mode == 1 else ordinary)
    writes = {C.string_at(a[2]).decode(): a[0] for _, a in fw.calls('write_int_config')}
    assert writes == {'DSEXROOM': 7, 'DSEFSET': tuning(6, smart, 2, 2), 'DSESTAGE': tuning(10, 3, 3),
                      'DSEDIRSET': tuning(6, 2, 3)}
    with closing(host.Fw(library, tmp_path)) as reboot:
        Config(reboot, **(saved | writes))
        assert pod_value(reboot, 'POD_ROOM') == 5 and pod_value(reboot, 'POD_SURROUND') == mode
        assert mix(reboot) == mix(fw) and not reboot.calls('write_int_config')
        assert pod_value(reboot, 'POD_CONTRAST') == 1
    if mode != 1:
        assert step(POD['POD_SURROUND']) and shared['/tmp/q2crossfeed'] == DIRECT
    for leave in ('POD_SURROUND', 'POD_CROSSFEED'):
        assert step(POD[leave]) and shared['/tmp/q2crossfeed'] == ordinary
        assert step(POD['POD_SURROUND']) and shared['/tmp/q2crossfeed'] == DIRECT
    assert step(POD['POD_DYNAMICS']) and shared['/tmp/q2crossfeed'] == DIRECT & ~(2 << 9)
    assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == STUDIO


@pytest.mark.parametrize('mode', [0, 1, 2])
def test_a_width_preview_blocks_preset_and_power_changes_until_saved(fw, mode):
    from test_misc import xf
    p, shared = dsp_page(fw, SURROUND=mode, CROSSFEED=2, DSEXROOM=3, STEREOWIDTH=6, WIDTHMODE=1)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert pod_value(fw, 'POD_ROOM') == 3
    xf(fw).page, xf(fw).ctx = p.page, 8  # XFADE_WIDTH
    fw.fn('width_preview', None, C.c_int)(9)
    heard = shared['/tmp/q2crossfeed']
    assert not step(POD['POD_ROOM']) and not step(POD['POD_SURROUND'])
    apply = fw.fn('eq_preset_output', C.c_char_p, C.POINTER(Preset))
    for preset in (Preset(width=11), Preset(width_mode=3), Preset(room=5)):
        assert apply(C.byref(preset)) == b'EQ applied. Check output settings'
    assert not p.config and shared['/tmp/q2crossfeed'] == heard
    assert pod_value(fw, 'POD_ROOM') == 3 and pod_value(fw, 'POD_SURROUND') == mode
    assert fw.fn('width_save', C.c_int)()
    xf(fw).page = None
    assert step(POD['POD_ROOM']) and pod_value(fw, 'POD_ROOM') == 6
    assert mix(fw) == ((10, 3, 3) if mode == 1 else (9, 0, 0))
    assert ('Q2POD', 'DSESTAGE', tuning(10, 3, 3)) in p.config
    assert ('Q2POD', 'DSEFSET' if mode == 1 else 'DSEPLAIN',
            tuning(9, 3, 1) if mode == 1 else tuning(9, 0, 0)) in p.config


@pytest.mark.parametrize('mode', [0, 1, 2])
def test_an_eq_room_choice_alone_keeps_dse_power_and_crossfeed_priority(fw, mode):
    p, shared = dsp_page(fw, SURROUND=mode, CROSSFEED=2, DSEXROOM=3, DYNAMICS=1)
    apply = fw.fn('eq_preset_output', C.c_char_p, C.POINTER(Preset))
    assert not apply(C.byref(Preset(room=5)))  # Studio
    assert pod_value(fw, 'POD_SURROUND') == mode and pod_value(fw, 'POD_ROOM') == 4
    assert ('Q2POD', 'DSEXROOM', 4) in p.config
    if mode != 1:
        assert shared['/tmp/q2crossfeed'] == 2 | (1 << 9)
        assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
    assert shared['/tmp/q2crossfeed'] == STUDIO


@pytest.mark.parametrize('mode', [0, 1, 2])
def test_eq_overrides_follow_the_named_room_while_paused(fw, mode):
    _, shared = dsp_page(fw, SURROUND=mode, CROSSFEED=2, DSEXROOM=3)
    apply = fw.fn('eq_preset_output', C.c_char_p, C.POINTER(Preset))
    # Studio with 110%, Smart Width Off and Dynamics Low.
    assert not apply(C.byref(Preset(room=5, width=7, width_mode=1, dynamics=2)))
    if mode != 1:
        assert mix(fw) == (5, 0, 0) and shared['/tmp/q2crossfeed'] == 2
        assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
    assert mix(fw) == (6, 0, 1)


def test_legacy_auto_bias_activates_auto_and_a_rejected_stage_bias_cannot_clear_mono(fw):
    p, shared = dsp_page(fw, SURROUND=0, DSEXROOM=10, MONO=1, NIGHTLISTEN=2, DSEFSET=tuning(9, 3, 0))
    apply = fw.fn('eq_preset_output', C.c_char_p, C.POINTER(Preset))
    for room in (0, 9):
        assert apply(C.byref(Preset(room=room, surround=2, width_mode=3 | (11 << 3))))
    assert not p.config
    assert not apply(C.byref(Preset(room=4, surround=2, width_mode=11 << 3)))
    assert mix(fw) == (9, 2, 0)
    assert shared['/tmp/q2crossfeed'] == (SPATIAL & ~(3 << 9)) | (10 << 16)


@pytest.mark.parametrize('mode', [0, 2])
def test_stage_eq_overrides_never_escape_to_ordinary_stereo(fw, mode):
    p, shared = dsp_page(fw, SURROUND=mode, DSEXROOM=3, CROSSFEED=2)
    apply = fw.fn('eq_preset_output', C.c_char_p, C.POINTER(Preset))
    assert not apply(C.byref(Preset(room=9, width=11, width_mode=4, dynamics=4)))
    assert mix(fw) == (5, 0, 0) and shared['/tmp/q2crossfeed'] == 2
    assert ('Q2POD', 'DSESTAGE', tuning(10, 3, 3)) in p.config
    assert fw.fn('channel_step', C.c_int, C.c_int)(POD['POD_SURROUND'])
    assert shared['/tmp/q2crossfeed'] == STAGE


@pytest.mark.parametrize('saved', [None, 0, 1, 2, 3])
def test_each_rooms_dynamics_survive_a_restart(fw, library, tmp_path, saved):
    previous = dict(SURROUND=1, DSEXROOM=4, DSESTDSP=38, DSECONTRAST=0, STEREOWIDTH=21, WIDTHMODE=2)
    if saved is not None:
        previous['DSEFDSP'] = 29 + 42 * saved
    Config(fw, **previous)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_ROOM']) and mix(fw) == (8, 2, 3 if saved is None else saved)
    # Explicitly change Spatial. A subsequent edit to Studio cannot change it.
    edited = {None: 1, 0: 3, 1: 2, 2: 0, 3: 1}[saved]
    assert step(POD['POD_DYNAMICS']) and mix(fw)[2] == edited
    assert step(POD['POD_ROOM']) and mix(fw) == (10, 3, 3)
    assert step(POD['POD_ROOM']) and mix(fw) == (17, 2, 3)
    assert step(POD['POD_ROOM']) and mix(fw) == (17, 2, 0)
    assert step(POD['POD_DYNAMICS']) and mix(fw)[2] == 3
    writes = {C.string_at(a[2]).decode(): a[0] for _, a in fw.calls('write_int_config')}
    with closing(host.Fw(library, tmp_path)) as reboot:
        Config(reboot, **(previous | writes))
        assert mix(reboot) == (17, 2, 3) and not reboot.calls('write_int_config')
        step = reboot.fn('channel_step', C.c_int, C.c_int)
        assert step(POD['POD_ROOM']) and mix(reboot) == (8, 2, edited)
        assert step(POD['POD_ROOM']) and mix(reboot) == (10, 3, 3)
        assert step(POD['POD_ROOM']) and mix(reboot) == (17, 2, 3)
        assert step(POD['POD_ROOM']) and mix(reboot) == (17, 2, 3)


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


@pytest.mark.parametrize('level, mode, heard', [(2, 1, FULL_RANGE | 4 | 4 << 11), (2, 2, 2), (0, 2, FULL_RANGE | 4 | 4 << 11), (0, 0, 0)])
def test_width_follows_all_outputs_and_only_the_active_headphone_effect_follows_bluetooth(fw, level, mode, heard):
    player, shared, way = Player(fw), Shared(fw), [BLUETOOTH]
    Config(fw, EQOUTPUT=b'0', CROSSFEED=str(level).encode(), SURROUND=str(mode).encode(), STEREOWIDTH=b'7', DSESTDSP=b'7')
    fw.mock('mclGetOutputWay', lambda *_: way[0])
    for way[0] in (BLUETOOTH, USB, BLUETOOTH):
        player.now += 500
        fw.fn('headset_eq_poll', None)()
        assert shared['/tmp/q2crossfeed'] == (8 << 3) | (heard if way[0] == BLUETOOTH else 0)
        assert fw.var('peq_chained', C.c_int).value == 1


@pytest.mark.parametrize('choice', [0, 1, 2, 3, 4, 7])
@pytest.mark.parametrize('mode, width', [(1, 17), (2, 31)])
def test_smart_width_and_dynamics_stay_on_when_surround_leaves_the_jack(fw, choice, mode, width):
    player, shared, way = Player(fw), Shared(fw), [HEADPHONE]
    Config(fw, STEREOWIDTH=b'16', WIDTHMODE=mode, DYNAMICS=b'2', SURROUND=b'1', DSEXROOM=str(choice).encode(),
           DSESPDSP=b'121', DSEFDSP=b'121', DSESTDSP=b'121', DSEDIRECT=b'121')
    fw.var('g_po_status', C.c_ubyte).value = 1
    fw.mock('mclGetOutputWay', lambda *_: way[0])
    active = FULL_RANGE | 4 | {3: 3, 7: 5}.get(choice, 4) << 11
    for way[0], line, room in [(HEADPHONE, 0, active), (HEADPHONE, 1, 0), (USB, 0, 0), (BLUETOOTH, 0, active)]:
        fw.var('g_output_way', C.c_ubyte).value = line
        player.now += 500
        fw.fn('headset_eq_poll', None)()
        assert shared['/tmp/q2crossfeed'] == (2 << 9) | 256 | (width << 3) | room


def test_auto_does_not_spill_into_the_room_dynamics_or_change_on_a_failed_save(fw):
    shared = Shared(fw)
    Config(fw, STEREOWIDTH=10, WIDTHMODE=2, SURROUND=1)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_ROOM']) and step(POD['POD_DYNAMICS'])
    assert step(POD['POD_DYNAMICS']) and mix(fw) == (10, 2, 2)
    assert (b'DSEFSET', tuning(10, 2, 2)) in [(C.string_at(a[2]), a[0]) for _, a in fw.calls('write_int_config')]
    word = FULL_RANGE | (3 << 11) | (2 << 9) | 256 | (31 << 3) | 4
    assert shared['/tmp/q2crossfeed'] == word
    fw.mock('write_int_config', lambda *_: -1)
    assert not step(POD['POD_WIDTH_MODE'])
    assert mix(fw) == (10, 2, 2) and shared['/tmp/q2crossfeed'] == word


def test_a_crossfeed_pause_preserves_the_selected_preset(fw):
    Config(fw, DYNAMICS=2, CROSSFEED=1, DSEXROOM=4)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_SURROUND']) and shared['/tmp/q2crossfeed'] == STUDIO
    for word in (SPATIAL, STAGE, DIRECT, STUDIO):
        assert step(POD['POD_ROOM']) and shared['/tmp/q2crossfeed'] == word
        assert step(POD['POD_CROSSFEED']) and mix(fw)[2] == 2
        assert shared['/tmp/q2crossfeed'] == (2 << 9) | 1
        assert step(POD['POD_SURROUND']) and shared['/tmp/q2crossfeed'] == word
    fw.mock('write_int_config', lambda *_: -1)
    assert not step(POD['POD_DYNAMICS']) and mix(fw)[2] == 0
    assert shared['/tmp/q2crossfeed'] == STUDIO


@pytest.mark.parametrize('leave', ['POD_SURROUND', 'POD_CROSSFEED'])
@pytest.mark.parametrize('room, first, second', [(4, 17, 8), (3, 8, 17)])
@pytest.mark.parametrize('dyn', [0, 1, 2, 3])
def test_changing_an_inactive_preset_keeps_its_dynamics_separate_from_stereo(fw, leave, room, first, second, dyn):
    mixes = {key: width + 21 + 42 * dyn for key, width in [('DSESTDSP', 17), ('DSEFDSP', 8)]}
    Config(fw, SURROUND=1, DSEXROOM=room, CROSSFEED=1, DYNAMICS=2, WIDTHMODE=1, STEREOWIDTH=21, **mixes)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert mix(fw) == (first, 1, dyn)
    assert step(POD[leave]) and mix(fw) == (5, 1, 2)
    if room == 3:
        for target in (6, 5):
            assert step(POD['POD_ROOM']) and mix(fw) == (5, 1, 2)
            assert pod_value(fw, 'POD_ROOM') == target
    assert step(POD['POD_ROOM']) and mix(fw) == (5, 1, 2)
    assert pod_value(fw, 'POD_SURROUND') == (0 if leave == 'POD_SURROUND' else 2)
    assert pod_value(fw, 'POD_CONTRAST') == (room == 4)
    assert step(POD['POD_SURROUND']) and mix(fw) == (second, 2, dyn)


@pytest.mark.parametrize('failed', [b'SURROUND', b'tuning'])
@pytest.mark.parametrize('room, first, second', [(4, 17, 8), (3, 8, 17)])
def test_retry_after_partial_activation_keeps_the_width_implicit(fw, failed, room, first, second):
    Config(fw, DSEXROOM=room)
    if failed == b'tuning':
        failed = b'DSESTSET' if room == 4 else b'DSEFSET'
    step = fw.fn('channel_step', C.c_int, C.c_int)
    fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == failed))
    assert not step(POD['POD_SURROUND'])
    assert not any(C.string_at(a[2]) in (b'DSESTDSP', b'DSEFDSP') for _, a in fw.calls('write_int_config'))
    fw.mock('write_int_config', lambda *_: 0)
    if not pod_value(fw, 'POD_SURROUND'):
        assert step(POD['POD_SURROUND'])
    assert mix(fw) == (first, 2, 3 if room == 3 else 0)
    if room == 3:
        assert step(POD['POD_ROOM']) and mix(fw) == (10, 3, 3)
        assert step(POD['POD_ROOM']) and mix(fw) == (17, 2, 3)
    assert step(POD['POD_ROOM']) and mix(fw) == (second, 2, 3 if room == 4 else 0)


def test_a_refused_room_change_keeps_the_live_mix_and_a_retry_updates_the_same_word(fw):
    shared = Shared(fw)
    Config(fw, SURROUND=b'1', DSEXROOM=b'0', STEREOWIDTH=b'17', WIDTHMODE=b'1', DYNAMICS=b'2')
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    fw.fn('crossfeed_sync', None)()
    mapped = shared.files['/tmp/q2crossfeed']
    assert mapped.value == LEGACY_STUDIO
    step = fw.fn('channel_step', C.c_int, C.c_int)
    for failed in (b'DSESTSET', b'DSEFSET', b'DSEXROOM'):
        fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == failed))
        assert not step(POD['POD_ROOM'])
        assert pod_value(fw, 'POD_ROOM') == 4 and mapped.value == LEGACY_STUDIO
    fw.mock('write_int_config', lambda *_: 0)
    assert step(POD['POD_ROOM']) and mapped.value == SPATIAL
    for failed in (b'DSESTAGE', b'DSEXROOM'):
        fw.mock('write_int_config', lambda v, s, k, *_: -int(C.string_at(k) == failed))
        assert not step(POD['POD_ROOM'])
        assert pod_value(fw, 'POD_ROOM') == 3 and mapped.value == SPATIAL
    fw.mock('write_int_config', lambda *_: 0)
    assert step(POD['POD_ROOM']) and mapped.value == STAGE
    assert step(POD['POD_ROOM']) and mapped.value == DIRECT
    assert step(POD['POD_ROOM']) and mapped.value == LEGACY_STUDIO


def test_the_room_follows_surround_through_a_crossfeed_pause_without_losing_the_choice(fw):
    ui, win, view, settings, _ = settings_page(fw, MINIMAL, 'playset_page', 'scroll_view_playset',
                                              CROSSFEED=b'3', SURROUND=b'1', DSEXROOM=b'0', STEREOWIDTH=b'17', WIDTHMODE=b'1',
                                              DSEFBIAS=b'5', DSESTBIAS=b'13', WIDTHBIAS=b'1')
    playset(fw, ui, view)
    shared = Shared(fw)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    fw.var('settings__playset_sub', C.c_int).value = c_enum('PLAY_MAIN')['PLAY_DSE']
    fw.fn('ringnav_audioset', C.c_int, C.c_void_p, C.c_void_p)(win.addr, None)
    power = row(ui, view, 'DSE')
    room = row(ui, view, 'Presets')
    contrast = row(ui, view, 'Spectral Contrast')
    assert value(ui, room) == 'Studio' and contrast.visible
    click(ui, room)
    mapped = shared.files['/tmp/q2crossfeed']
    assert value(ui, room) == 'Spatial' and mapped.value == SPATIAL | (5 << 16)
    width = row(ui, view, 'Width')
    assert value(ui, width) == 'Auto +5'
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_CROSSFEED'])
    assert value(ui, power) == 'Paused' and value(ui, room) == 'Spatial'
    assert contrast.visible and mapped.value == 256 | (18 << 3) | 3
    assert value(ui, width) == '115%'
    assert step(POD['POD_CROSSFEED'])
    assert value(ui, room) == 'Spatial' and contrast.visible and mapped.value == SPATIAL | (5 << 16)
    assert settings.written == [('DSESTSET', tuning(17, 1, 1)), ('DSEFSET', tuning(17, 2, 3)),
                                ('DSEXROOM', 3), ('SURROUND', 2), ('CROSSFEED', 0)]
    assert value(ui, width) == 'Auto +5'
    click(ui, width)
    assert fw.calls('navigator_to') and mix(fw) == (17, 2, 3)
    click(ui, row(ui, view, 'Dynamics'))
    click(ui, contrast)
    assert mapped.value == (2 << 14) | AUTO_WIDTH | (1 << 9) | 4 | (3 << 11) | (5 << 16)
    click(ui, power)
    ordinary = 256 | (18 << 3)
    assert value(ui, power) == 'Off' and value(ui, room) == 'Spatial' and mapped.value == ordinary
    assert value(ui, width) == '115%'
    for name in ('Stage', 'Off', 'Studio'):
        click(ui, room)
        assert value(ui, room) == name and mapped.value == ordinary
    click(ui, power)
    assert value(ui, power) == 'On' and mapped.value == LEGACY_STUDIO
    assert value(ui, width) == '115%'
    click(ui, room)
    assert value(ui, width) == 'Auto +5' and value(ui, contrast) == 'Presence only'


@pytest.mark.parametrize('saved', [0, 1, 2])
def test_contrast_follows_power_until_a_preset_is_selected(fw, saved):
    shared = Shared(fw)
    Config(fw, SURROUND=0, DSECONTRAST=saved, DSEPHASE=2, DSEDEPTH=20)
    fw.mock('mclGetOutputWay', lambda *_: BLUETOOTH)
    step = fw.fn('channel_step', C.c_int, C.c_int)
    assert step(POD['POD_SURROUND'])
    mapped = shared.files['/tmp/q2crossfeed']
    assert mapped.value == (LEGACY_STUDIO & ~FULL_RANGE) | (saved << 14)
    for word in (SPATIAL, STAGE, DIRECT, (LEGACY_STUDIO & ~FULL_RANGE) | (saved << 14)) * 4:
        assert step(POD['POD_ROOM']) and mapped.value == word
        assert step(POD['POD_SURROUND']) and mapped.value == 0
        assert step(POD['POD_SURROUND']) and mapped.value == word


@pytest.mark.parametrize('width, dynamics, word', [(5, 0, 0), (5, 1, 512), (4, 0, 5 << 3), (5, 3, 1536), (5, 4, 0)])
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
