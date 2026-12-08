"""Startup GIF validation and flash installation through the firmware host harness."""
import base64
import ctypes as C
import struct

import pytest

from conftest import Card, block
from test_coverflow import Hung, statuses
from test_language import statfs_free

DST = '/mnt/data/startup.gif'
SRC = '/mnt/data/startup-input.gif'
PAL = '/mnt/data/startup-pal.png'
INPUT = '/mnt/mmc/.q2/bootanimations/test.gif'


def gif(delays=(10,), w=375, h=320, rect=(0, 0, 1, 1), local=False, global_=True, version=b'GIF89a'):
    palette = b'\x00\x00\x00\xff\xff\xff'
    head = version + struct.pack('<HHBBB', w, h, 128 if global_ else 0, 0, 0)
    frame = b'\x2c' + struct.pack('<HHHHB', *rect, 128 if local else 0) + b'\x02'
    # The local colour table precedes the LZW minimum code size.
    if local:
        frame = frame[:-1] + palette + frame[-1:]
    frame += b'\x02\x44\x01\x00'
    return head + (palette if global_ else b'') + b''.join(
        b'\x21\xf9\x04\x00' + struct.pack('<H', d) + b'\x00\x00' + frame for d in delays) + b'\x3b'


def valid(fw, raw, w=375, h=320):
    fn = fw.fn('bootanim__valid_gif', C.c_int, C.c_void_p, C.c_uint, C.c_uint, C.c_uint)
    if raw is None:
        return fn(None, 0, w, h)
    p = block(fw, raw, size=len(raw))
    try:
        return fn(p, len(raw), w, h)
    finally:
        fw.fn('free', None, C.c_void_p)(p)


@pytest.mark.parametrize('delays, expected', [
    ((10,), 1), ((0,), 1), ((1,), 1), ((2,), 0), ((5,), 0),
    ((6,), 1), ((6,) * 10, 0), ((6, 7, 7) * 15, 1),
    ((7,) * 46, 0), ((10,) * 30, 1), ((10,) * 31, 0),
    ((300,), 1), ((301,), 0), ((), 0),
])
def test_timing(fw, delays, expected):
    assert valid(fw, gif(delays)) == expected


@pytest.mark.parametrize('kwargs', [
    {'w': 320}, {'h': 375}, {'rect': (0, 0, 0, 1)},
    {'rect': (0, 0, 1, 0)}, {'rect': (375, 0, 1, 1)},
    {'rect': (0, 320, 1, 1)}, {'version': b'BAD89a'},
])
def test_rejects_wrong_header_or_rectangle(fw, kwargs):
    assert not valid(fw, gif(**kwargs))


def test_tables_versions_and_extensions(fw):
    assert valid(fw, gif(version=b'GIF87a'))
    assert valid(fw, gif(local=True, global_=False))
    raw = gif()
    assert valid(fw, raw[:19] + b'\x21\xfe\x01x\x00' + raw[19:])
    assert not valid(fw, raw + b'x')
    assert not valid(fw, None)
    for end in range(len(raw)):
        assert not valid(fw, raw[:end]), end
    for offset, value in [(19, 0xff), (21, 3), (26, 1)]:
        bad = bytearray(raw)
        bad[offset] = value
        assert not valid(fw, bytes(bad))


class Startup(C.Structure):
    _fields_ = [('page', C.c_void_p), ('row', C.c_void_p), ('files', C.c_void_p),
                ('src', C.c_char * 600), ('n', C.c_int), ('want', C.c_int),
                ('timer', C.c_uint), ('thread', C.c_ulong),
                ('busy', C.c_int), ('ok', C.c_int),
                ('preview_gen', C.c_uint), ('previews', C.c_char * 64)]


def state(fw):
    return fw.var('bootanim__su', Startup)


def job(fw):
    state(fw).src = INPUT.encode()
    state(fw).busy = 1
    fw.fn('bootanim__job', C.c_void_p, C.c_void_p)(None)
    assert state(fw).busy == 0
    return state(fw).ok


@pytest.mark.parametrize('case', ['success', 'bad-input', 'missing', 'oversize', 'no-space',
                                  'fork', 'ffmpeg', 'timeout', 'bad-output', 'rename',
                                  'write', 'close'])
def test_install_is_transactional(fw, case):
    original = gif(w=320, h=375)
    output = gif((20,), w=320, h=375)
    card = Card(fw, {DST: original, INPUT: gif()})
    statfs_free(fw, 0 if case == 'no-space' else 64 * 1024 * 1024)
    statuses(fw, 0)
    if case == 'missing':
        del card.files[INPUT]
    if case == 'bad-input':
        card.files[INPUT] = b'bad'
    if case == 'oversize':
        card.files[INPUT] = b'x' * (512 * 1024 + 1)
    if case == 'fork':
        fw.mock('fw_fork', lambda *_: -1)
    if case == 'ffmpeg':
        statuses(fw, 256)
    if case == 'timeout':
        hung = Hung(fw)
    if case in ('success', 'bad-output', 'rename'):
        card.files[DST + '.tmp'] = gif() if case == 'bad-output' else output
    if case == 'rename':
        card.fail_rename = True
    if case == 'write':
        card.fail_write = True
    if case == 'close':
        card.fail_close = True
    assert job(fw) == (case == 'success')
    assert card.files[DST] == (output if case == 'success' else original)
    assert not set((SRC, PAL, DST + '.tmp')) & card.files.keys()
    if case == 'timeout':
        assert hung.killed == [(1234, 9)] and not hung.blocked


def test_staged_bytes_are_the_validated_input(fw):
    raw = gif()
    card = Card(fw, {INPUT: raw})
    state(fw).src = INPUT.encode()
    assert fw.fn('bootanim__stage', C.c_int)() == 1
    assert card.files[SRC] == raw
    card.files[INPUT] = b'changed'
    assert card.files[SRC] == raw


def test_progress_click_does_not_select_default(fw):
    su = state(fw)
    su.want = 2
    assert fw.fn('bootanim__preparing', C.c_int, C.c_void_p, C.c_void_p)(None, None) == 0
    assert su.want == 2 and su.timer == 0
    su.busy = 1
    assert fw.fn('bootanim__poll', C.c_int, C.c_void_p)(None) == 8
    assert fw.fn('bootanim__pick', C.c_int, C.c_void_p, C.c_void_p)(None, None) == 0
    assert su.want == 2 and su.timer == 0

# A real 100x85 baseline RGB JPEG, encoded once to avoid a test dependency on Pillow.
JPEG = base64.b64decode(
    '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEY'
    'Gh0dHx8fExciJCIeJBweHx7/2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4e'
    'Hh4eHh4eHh4eHh4eHh7/wAARCABVAGQDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAA'
    'AAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAb/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCXgK5GgAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP/2Q=='
)
PREVIEW = INPUT[:-4] + '.jpg'
COPY = '/tmp/q2-startup-test/0.jpg'


def preview_valid(fw, raw):
    fn = fw.fn('bootanim__valid_preview', C.c_int, C.c_void_p, C.c_uint)
    if raw is None:
        return fn(None, 0)
    p = block(fw, raw, size=len(raw))
    try:
        return fn(p, len(raw))
    finally:
        fw.fn('free', None, C.c_void_p)(p)


def test_preview_bounds(fw):
    assert preview_valid(fw, JPEG)
    sof = JPEG.index(b'\xff\xc0')
    sos = JPEG.index(b'\xff\xda')
    for raw in (None, b'', gif(), JPEG + b'x', JPEG + b'x' * 32768,
                JPEG[:sof+1] + b'\xc2' + JPEG[sof+2:],  # progressive
                JPEG[:sof+5] + b'\xff\xff' + JPEG[sof+7:],  # oversized height
                JPEG[:sof+7] + b'\xff\xff' + JPEG[sof+9:],  # oversized width
                JPEG[:sos] + JPEG[sof:sos] + JPEG[sos:],  # second frame
                JPEG[:-2] + b'\xff\xda' + JPEG[sos+2:]):  # second scan
        assert not preview_valid(fw, raw)
    for end in range(len(JPEG)):
        assert not preview_valid(fw, JPEG[:end]), end


@pytest.mark.parametrize('case', ['success', 'missing', 'invalid', 'oversize', 'write', 'close'])
def test_preview_snapshot(fw, case):
    card = Card(fw, {} if case == 'missing' else {PREVIEW: JPEG})
    if case == 'invalid':
        card.files[PREVIEW] = gif()
    if case == 'oversize':
        card.files[PREVIEW] = b'x' * 32769
    card.fail_write = case == 'write'
    card.fail_close = case == 'close'
    stage = fw.fn('bootanim__stage_preview', C.c_int, C.c_char_p, C.c_char_p)
    assert stage(PREVIEW.encode(), COPY.encode()) == (case == 'success')
    if case == 'success':
        card.files[PREVIEW] = b'changed after validation'
        assert card.files[COPY] == JPEG
    else:
        assert COPY not in card.files
