"""patch/video.c, q2video (docs/internals.md#q2video): Spotify's sink (-s), run whole as the program it is
(video_host.py) on a Q2 made of its stubs (Q2 below).

The sound thread is a model as the main loop sees it (au.done at the sound's end, au.error when the output is lost); it
runs for real on its own and where a test says so. Expected values come from what video.c's comments and
docs/internals.md say it does."""
import ctypes as C
import json
import os
import struct
from array import array
from collections.abc import Iterator

import pytest

import host
import video_host

URL = 'http://radio.example/stream'
JACK, BT, USB = 'plughw:0,0', 'plug:bluealsa', 'usb'  # the outputs demo names (output_volume.c output_device)
SINK_SOCK = '/tmp/q2sink.sock'
MONO, SWAP = '/tmp/q2mono', '/tmp/q2swap'
DEMO_FDS = (3, 5, 9)  # descriptors q2video inherits from demo, the first one past stdio's among them
O_CLOEXEC = 0x80000  # MIPS o32's number, as video.c declares it
EBUSY, ENODEV, EPIPE = 16, 19, 32
DAC_PCM, DAC_MUTE = 0xc0044d1b, 0xc0044d1f  # /dev/shanling_dac's, as hciplayer sets them
POLLIN, POLLHUP = 1, 0x10
S16_LE, RW_INTERLEAVED = 2, 3  # alsa-lib's SND_PCM_FORMAT_ and SND_PCM_ACCESS_
STRERROR = {EBUSY: b'Device or resource busy', ENODEV: b'No such device', EPIPE: b'Broken pipe'}
CARDS = b' 0 [Codec          ]: Codec - Q2 Codec\n                      Q2 Codec\n'


class Au(C.Structure):
    """video.c's au: the sound thread's state, shared with the main loop."""
    _fields_ = [('pcm', C.c_void_p), ('gain', C.c_int), ('done', C.c_int), ('error', C.c_char * 64)]


class PollFd(C.Structure):
    _fields_ = [('fd', C.c_int), ('events', C.c_short), ('revents', C.c_short)]


def i32(x):
    """An int argument as its stub got it, in a 64-bit register."""
    return C.c_int(x).value


def curve(v):
    """hciplayer's soft volume for v in 1/65536: 0.002 v under 50, then 0.1 + 0.018 (v - 50), 1 at 100."""
    v = min(max(v, 0), 100)
    return 65536 * (2 * v if v < 50 else 100 + 18 * (v - 50)) // 1000


def plan(end=None, lost=None):
    """The sound a pipe carries, for the sound thread's model (absolute ms): the pipe ends, the output is lost."""
    return {'end': end, 'lost': lost}


def pcm(frames):
    """Stereo S16 with its two channels apart, the extremes among them."""
    out = array('h')
    for i in range(frames):
        out.extend(((i * 523) % 65536 - 32768, 32767 - (i * 211) % 65536))
    return out


def mix(sound, mono, swap):
    """Mono Audio (each frame's channels their mean) then the channel swap, as the sound thread applies them."""
    out = array('h', sound)
    for i in range(0, len(out), 2):
        if mono:
            out[i] = out[i + 1] = (out[i] + out[i + 1]) >> 1
        if swap:
            out[i], out[i + 1] = out[i + 1], out[i]
    return out


class Pipe:
    """A pipe from its read end: the pieces its writer sends, (time, bytes or a function making them), then EOF."""
    def __init__(self):
        self.pieces: Iterator[tuple] = iter(())
        self.head: tuple | None = None
        self.buf = b''
        self.plan: dict | None = None

    def feed(self, pieces):
        self.pieces = iter(pieces)
        self.head = next(self.pieces, None)

    def ready(self, now):
        """When a read won't block: now (data or EOF) or a later time."""
        return now if self.buf or self.head is None else max(now, self.head[0])

    def data(self, now):
        return self.ready(now) == now and (bool(self.buf) or self.head is not None)

    def read(self, now, n):
        """Up to n bytes, b'' at EOF, None if it would block."""
        if self.ready(now) != now:
            return None
        if not self.buf and self.head is not None:
            data, self.head = self.head[1], next(self.pieces, None)
            self.buf = data() if callable(data) else data
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


class End:
    """A descriptor's end of a pipe."""
    def __init__(self, pipe, write):
        self.pipe, self.write = pipe, write


class OpenFile:
    def __init__(self, path):
        self.path, self.pos = path, 0


class Q2:
    """The Q2 around q2video: each call it makes is answered here. The clock (ms) moves only when it polls, sleeps
    or blocks; files, stdin's pipe, the DAC, ALSA and demo's datagram keys."""
    def __init__(self, video):
        self.v = video
        self.au = video.var('video__au', Au)
        self.stop = C.c_int.in_dll(video.lib, 'fw_video_stop')
        self.t0 = self.now = 3_600_000  # CLOCK_MONOTONIC: an hour after boot
        self.horizon = 120_000
        self.fds: dict[int, object] = {0: 'stdin', 1: 'stdout', 2: 'stderr', **{fd: 'demo' for fd in DEMO_FDS}}
        self.closed: list[int] = []
        self.files: dict[str, bytes] = {'/proc/asound/cards': CARDS}
        self.maps: dict[str, C.c_int] = {}
        self.unlinked: list[tuple] = []
        self.buffers: list[object] = []
        self.errors: list[str] = []
        self.sleeps: list[tuple] = []
        self.env: list[tuple] = []
        self.setenv_ok = True
        self.busy: dict[str, int] = {}  # a PCM's open says EBUSY until ms after t0: hciplayer still holds it
        self.params_busy: dict[str, int] = {}  # bluealsa claims its PCM at set_params
        self.pcm_name = ''
        self.pcm_log: list[tuple] = []
        self.rate = 0
        self.written = array('h')
        self.write_answers: list[int] = []
        self.strings: dict[int, int] = {}
        self.dac: list[tuple] = []
        self.real_writer = False  # the sound thread's body runs, whole, when it is started; else its model
        self.in_writer = False
        self.threads: list[int] = []
        self.sound: dict | None = None
        self.keys: list[tuple] = []
        self.listening = False
        self.bound: list[str] = []
        self.sockets: list[tuple] = []
        mocks = {'setenv': self.setenv, 'close': self.close, 'open': self.open, 'read': self.read, 'ioctl': self.ioctl,
                 'mmap': self.mmap, 'socket': self.socket, 'bind': self.bind, 'recv': self.recv, 'unlink': self.unlink,
                 'poll': self.poll, 'usleep': self.usleep, 'pthread_create': self.thread,
                 'snd_pcm_open': self.pcm_open, 'snd_pcm_set_params': self.pcm_params, 'snd_pcm_close': self.pcm('close'),
                 'snd_pcm_drain': self.pcm('drain'), 'snd_pcm_writei': self.writei, 'snd_pcm_recover': self.recover,
                 'snd_strerror': self.strerror}
        for name, fn in mocks.items():
            video.mock(f'fw_{name}', fn)

    # What a test does
    def run(self, *args):
        """q2video with args, to its end: main's status."""
        argv = [b'/usr/bin/q2video', *(a.encode() for a in args)]
        table = (C.c_char_p * (len(argv) + 1))(*argv)
        return self.v.fn('fw_video_run', C.c_int, C.c_int, C.POINTER(C.c_char_p))(len(argv), table)

    def writer_alone(self):
        """The sound thread's body on its own, as it runs once started."""
        self.in_writer = True
        status = self.v.fn('fw_video_writer', C.c_int)()
        self.in_writer = False
        return status

    def press(self, key, at):
        """demo's datagram key, at ms after the start."""
        self.keys.append((self.t0 + at, key))
        self.keys.sort(key=lambda k: k[0])

    def stdin(self, data=b'', piece=2048, sound=None, hook=None):
        """librespot's sound on stdin, data in pieces then EOF (hook(i) before the i-th); sound: the model's plan."""
        pipe = Pipe()
        def pieces():
            for i in range(0, len(data), piece):
                def chunk(i=i):
                    if hook:
                        hook(i // piece)
                    return data[i:i + piece]
                yield self.t0, chunk
        pipe.feed(pieces())
        pipe.plan = sound
        self.fds[0] = End(pipe, False)
        return pipe

    # What the test reads
    def events(self, *what):
        return [e[0] for e in self.pcm_log if e[0] in what]

    # The clock and the sound thread's model
    def advance(self, t):
        if t <= self.now:
            return
        self.hear(t)
        self.now = t
        if self.now - self.t0 > self.horizon and not self.in_writer:
            self.stop.value = 1

    def hear(self, t):
        """The sound thread from now to t: its plan's end, or the output lost."""
        s = self.sound
        if s is None or self.au.done:
            return
        if s['lost'] is not None and t >= s['lost']:
            self.au.error, self.au.done = b'write: No such device', 1
        if s['end'] is not None and t >= s['end']:
            self.au.done = 1

    # The system
    def alloc(self, obj, cloexec):
        fd = 0
        while fd in self.fds:
            fd += 1
        self.fds[fd] = obj
        return fd

    def setenv(self, name, value, overwrite, *_):
        self.env.append((C.string_at(name).decode(), C.string_at(value).decode(), i32(overwrite)))
        return 0 if self.setenv_ok else -1

    def close(self, fd, *_):
        fd = i32(fd)
        if self.fds.pop(fd, None) is None:
            return -1
        self.closed.append(fd)
        return 0

    def open(self, path, flags, *_):
        path, flags = C.string_at(path).decode(), i32(flags)
        obj: object = 'dac' if path == '/dev/shanling_dac' else OpenFile(path) if path in self.files else None
        return -1 if obj is None else self.alloc(obj, flags & O_CLOEXEC)

    def read(self, fd, buf, n, *_):
        obj = self.fds.get(i32(fd))
        if isinstance(obj, OpenFile):
            data = self.files.get(obj.path, b'')[obj.pos:obj.pos + n]
            obj.pos += len(data)
        elif isinstance(obj, End) and not obj.write:
            got = obj.pipe.read(self.now, n)
            if got is None and self.in_writer:  # the sound thread blocks; time goes on
                when = obj.pipe.ready(self.now)
                if when is not None:
                    self.advance(when)
                    got = obj.pipe.read(self.now, n)
            if got is None:
                self.errors.append(f'a read of {i32(fd)} that blocks for ever')
                return -1
            data = got
        else:
            return -1
        C.memmove(buf, data, len(data))
        return len(data)

    def unlink(self, path, *_):
        path = C.string_at(path).decode()
        self.unlinked.append((self.now, path))
        return 0 if self.files.pop(path, None) is not None else -1

    def mmap(self, addr, length, prot, flags, fd, offset):
        obj = self.fds.get(i32(fd))
        if isinstance(obj, OpenFile) and length == 4:
            if obj.path not in self.maps:
                self.maps[obj.path] = C.c_int(int.from_bytes(self.files[obj.path][:4].ljust(4, b'\0'), 'little', signed=True))
            return C.addressof(self.maps[obj.path])
        return -1

    def ioctl(self, fd, request, arg, *_):
        obj, request = self.fds.get(i32(fd)), request & 0xffffffff
        if obj != 'dac':
            return -1
        self.dac.append((self.now, request, C.c_int.from_address(arg).value))
        return 0

    def socket(self, domain, kind, protocol, *_):
        self.sockets.append((i32(domain), i32(kind) & ~O_CLOEXEC))
        return self.alloc('sock', i32(kind) & O_CLOEXEC)

    def bind(self, fd, addr, size, *_):
        path = C.string_at(addr + 2).decode()
        self.bound.append(path)
        if path in self.files:  # EADDRINUSE: a socket's node is there
            return -1
        self.files[path] = b''
        self.listening = True
        return 0

    def recv(self, fd, buf, n, flags, *_):
        if self.fds.get(i32(fd)) != 'sock' or not self.listening or not self.keys or self.keys[0][0] > self.now:
            self.errors.append('a recv that blocks')
            return -1
        data = self.keys.pop(0)[1][:n]
        C.memmove(buf, data, len(data))
        return len(data)

    def poll(self, fds, n, timeout, *_):
        table, timeout = (PollFd * n).from_address(fds), i32(timeout)
        times = [t for t in (self.ready(p.fd) for p in table if p.fd >= 0) if t is not None]
        if timeout >= 0:
            times.append(self.now + timeout)
        if not times:
            self.errors.append('a poll that waits for ever')
            self.stop.value = 1
            return 0
        self.advance(min(times))
        for p in table:
            p.revents = self.revents(p.fd) if p.fd >= 0 else 0
        return sum(p.revents != 0 for p in table)

    def ready(self, fd):
        obj = self.fds.get(fd)
        if obj == 'sock':
            return self.keys[0][0] if self.listening and self.keys else None
        if isinstance(obj, End) and not obj.write:
            return obj.pipe.ready(self.now)
        return None

    def revents(self, fd):
        obj = self.fds.get(fd)
        if obj == 'sock':
            return POLLIN if self.ready(fd) is not None and self.keys[0][0] <= self.now else 0
        if isinstance(obj, End) and not obj.write and obj.pipe.ready(self.now) == self.now:
            return POLLIN if obj.pipe.data(self.now) else POLLHUP
        return 0

    def usleep(self, us, *_):
        self.sleeps.append((self.now, us & 0xffffffff))
        self.advance(self.now + (us & 0xffffffff) // 1000)
        return 0

    def thread(self, thread, attr, start, arg, *_):
        C.c_ulong.from_address(thread).value = 0x7100 + len(self.threads)
        end = self.fds.get(0)  # the sound is stdin's
        self.threads.append(self.now)
        if self.real_writer:
            self.in_writer = True
            C.CFUNCTYPE(C.c_void_p, C.c_void_p)(start)(arg)
            self.in_writer = False
            return 0
        self.sound = (end.pipe.plan if isinstance(end, End) else None) or plan(end=self.now)  # no sound: EOF at once
        self.hear(self.now)
        return 0

    # ALSA
    def pcm_open(self, out, name, stream, mode, *_):
        name = C.string_at(name).decode()
        self.pcm_log.append(('open', self.now, name))
        if self.now < self.t0 + self.busy.get(name, 0):
            return -EBUSY
        self.pcm_name = name
        C.c_void_p.from_address(out).value = 0x6600
        return 0

    def pcm_params(self, pcm, fmt, access, channels, rate, resample):
        self.rate = rate & 0xffffffff
        self.pcm_log.append(('params', self.now, (i32(fmt), i32(access), i32(channels), self.rate, i32(resample))))
        return -EBUSY if self.now < self.t0 + self.params_busy.get(self.pcm_name, 0) else 0

    def pcm(self, what):
        def call(pcm, *_):
            self.pcm_log.append((what, self.now))
            return 0
        return call

    def writei(self, pcm, buf, frames, *_):
        answer = min(self.write_answers.pop(0), frames) if self.write_answers else frames
        if answer > 0:
            self.written.frombytes(C.string_at(buf, answer * 4))
        return answer

    def recover(self, pcm, err, silent, *_):
        self.pcm_log.append(('recover', self.now, i32(err), i32(silent)))
        return 0 if i32(err) == -EPIPE else i32(err)

    def strerror(self, err, *_):
        if i32(err) not in self.strings:
            text = C.create_string_buffer(STRERROR.get(-i32(err), b'Unknown error'))
            self.buffers.append(text)
            self.strings[i32(err)] = C.addressof(text)
        return self.strings[i32(err)]


@pytest.fixture(scope='session')
def q2video(tmp_path_factory):
    return video_host.build(tmp_path_factory.mktemp('q2video'), video_host.flags())


@pytest.fixture
def q2(q2video, tmp_path):
    loaded = host.Fw(q2video, tmp_path)
    world = Q2(loaded)
    yield world
    unknown = loaded.unknown()
    loaded.close()
    assert not world.errors, world.errors
    if unknown and os.environ.get('Q2_FW_STRICT'):
        pytest.fail(f'unmocked stubs with no known return type: {", ".join(unknown)}')


def sink(q2, device=BT, volume='h50'):
    """q2video -s DEVICE VOLUME, librespot's sink as spotify.c starts it."""
    return q2.run('-s', device, volume)


# The build
def test_everything_q2video_reaches_outside_itself_is_a_stub(q2video):
    types = json.loads((q2video.parent/'stubs.json').read_text())
    effects = {'unlink', 'open', 'ioctl', 'mmap', 'socket', 'bind', 'setenv', 'snd_pcm_open', 'snd_pcm_writei',
               'pthread_create'}
    assert {f'fw_{name}' for name in effects} <= set(types)
    assert not {name[3:] for name in types} & video_host.PURE
    assert None not in types.values()  # each declared in video.c, so strict mode knows what it returns
    assert not [name for name in types if 'fork' in name or 'exec' in name]  # it starts no process


# Starting
def test_too_few_arguments_touch_nothing(q2):
    assert q2.run(BT) == 2
    assert not q2.v.calls()


@pytest.mark.parametrize('args', [(BT, '/mnt/mmc/Videos/a clip.mp4', '60'), ('-r', JACK, URL), ('-r', BT, URL, '60')])
def test_a_run_that_is_not_the_sink_s_plays_nothing(q2, args):
    assert q2.run(*args) == 2
    assert not q2.pcm_log and not q2.sockets and not q2.unlinked


def test_alsa_s_lock_goes_and_demo_s_descriptors_close_before_anything_opens(q2):
    assert sink(q2) == 0
    calls = q2.v.calls()
    names = [name for name, _ in calls]
    first = min(names.index(n) for n in ('fw_socket', 'fw_snd_pcm_open'))
    assert names.index('fw_setenv') < first and q2.env == [('LIBASOUND_THREAD_SAFE', '0', 1)]
    closed = {i32(args[0]) for name, args in calls[:first] if name == 'fw_close'}
    assert set(DEMO_FDS) <= closed and not closed & {0, 1, 2}  # demo's go; stdio stays, stdin being Spotify's sound


def test_if_alsa_s_lock_can_t_be_turned_off_it_plays_nothing(q2):
    q2.setenv_ok = False
    assert sink(q2) == 1
    assert not q2.pcm_log and not q2.sockets


def test_a_stale_socket_left_by_an_earlier_run_still_takes_keys(q2):
    q2.files[SINK_SOCK] = b''
    q2.stdin(sound=plan())  # librespot's sound going on
    q2.press(b'q', 600)
    assert sink(q2) == 0
    assert q2.unlinked[0][1] == SINK_SOCK and q2.bound == [SINK_SOCK] and not q2.keys  # the quit came


def test_bluetooth_leaves_the_dac_alone(q2):
    assert sink(q2, BT, '60') == 0
    assert not q2.dac and q2.au.gain == curve(60)


# Sound
@pytest.mark.parametrize('cards, device', [
    (CARDS, 'plughw:1,0'),  # none listed: card 1, behind the headphone DAC's 0
    (CARDS + b' 1 [Loopback       ]: Loopback - Loopback\n                      Loopback 1\n'
     b' 2 [DAC            ]: USB-Audio - USB Audio DAC\n                      USB Audio DAC at usb-1, high speed\n', 'plughw:2,0'),
])
def test_usb_is_the_card_the_kernel_lists_as_usb_audio(q2, cards, device):
    q2.files['/proc/asound/cards'] = cards
    assert sink(q2, USB, 'h60') == 0
    assert [e[2] for e in q2.pcm_log if e[0] == 'open'] == [device]


@pytest.mark.parametrize('device, busy, opens', [(JACK, 1500, True), (JACK, 2500, False), (BT, 2500, True),
                                                 (BT, 5500, False), (USB, 2500, True), (USB, 5500, False)])
def test_the_pcm_is_tried_again_while_its_last_user_lets_go(q2, device, busy, opens):
    q2.busy['plughw:1,0' if device == USB else device] = busy
    assert sink(q2, device) == (0 if opens else 1)
    tries = [t - q2.t0 for what, t, *_ in q2.pcm_log if what == 'open']
    (step,) = {b - a for a, b in zip(tries, tries[1:])}  # evenly spaced
    if opens:
        assert tries[-2] < busy <= tries[-1] and q2.threads  # at the first try once it is let go
    else:  # given up at its last try before the limit: the headphone DAC's 2 s (docs/internals.md), Bluetooth's and USB's 5
        assert tries[-1] < (2000 if device == JACK else 5000) <= tries[-1] + step
        assert q2.au.error == b'open: Device or resource busy' and not q2.threads


@pytest.mark.parametrize('device, opens', [(BT, True), (JACK, False)])
def test_bluealsa_busy_at_its_params_is_waited_out_the_jack_is_not(q2, device, opens):
    q2.params_busy[device] = 1500
    assert sink(q2, device) == (0 if opens else 1)
    tries = [t - q2.t0 for what, t, *_ in q2.pcm_log if what == 'params']
    if opens:
        assert len({b - a for a, b in zip(tries, tries[1:])}) == 1 and tries[-2] < 1500 <= tries[-1]  # once it is free
    else:
        assert tries == [0] and q2.au.error == b'params: Device or resource busy' and q2.events('close') == ['close']


def test_the_pcm_is_s16_interleaved_stereo_at_librespot_s_rate(q2):
    sink(q2)
    (params,) = [e[2] for e in q2.pcm_log if e[0] == 'params']
    assert params == (S16_LE, RW_INTERLEAVED, 2, 44100, 1)


# Spotify's sink, its sound thread run whole
@pytest.mark.parametrize('volume, gain', [('60', curve(60)), ('25', curve(25)), ('100', 65536), ('h60', 65536)])
def test_spotify_s_sound_reaches_alsa_at_the_soft_volume_then_drains(q2, volume, gain):
    sound = pcm(4 * 1024 + 391)  # a short last block too
    q2.real_writer = True
    q2.stdin(sound.tobytes())
    assert sink(q2, BT, volume) == 0
    assert q2.written == array('h', [s * gain >> 16 for s in sound])
    assert q2.pcm_log[-1][0] == 'drain' and SINK_SOCK not in q2.files  # the buffer's last 200 ms still play


@pytest.mark.parametrize('mono, swap', [(1, 0), (0, 1), (1, 1)])
def test_spotify_on_the_jack_follows_mono_audio_and_the_channel_swap(q2, mono, swap):
    sound = pcm(2048)
    q2.files[MONO], q2.files[SWAP] = struct.pack('<i', mono), struct.pack('<i', swap)
    q2.real_writer = True
    q2.stdin(sound.tobytes())
    assert sink(q2, JACK, 'h100') == 0
    assert q2.written == mix(sound, mono, swap)
    assert [(r, v) for _, r, v in q2.dac[:2]] == [(DAC_PCM, 0), (DAC_MUTE, 0)]


def test_mono_audio_turned_on_mid_stream_applies_by_the_next_hundredth_chunk(q2):
    sound = pcm(512 * 300)
    q2.real_writer = True
    q2.stdin(sound.tobytes(), hook=lambda i: i == 150 and q2.files.update({MONO: struct.pack('<i', 1)}))
    assert sink(q2, JACK, 'h100') == 0
    cut = 200 * 512 * 2  # looked for every hundredth chunk till it appears
    assert q2.written[:cut] == sound[:cut] and q2.written[cut:] == mix(sound[cut:], 1, 0)


def test_mono_audio_turned_off_applies_from_the_next_chunk(q2):
    sound = pcm(512 * 20)
    q2.files[MONO] = struct.pack('<i', 1)
    q2.real_writer = True
    q2.stdin(sound.tobytes(), hook=lambda i: i == 10 and setattr(q2.maps[MONO], 'value', 0))
    assert sink(q2, JACK, 'h100') == 0
    cut = 10 * 512 * 2
    assert q2.written[:cut] == mix(sound[:cut], 1, 0) and q2.written[cut:] == sound[cut:]


def test_a_lost_device_ends_spotify_s_sink_without_a_drain(q2):
    q2.real_writer = True
    q2.stdin(pcm(4096).tobytes())
    q2.write_answers = [512, -ENODEV]
    assert sink(q2) == 0
    assert q2.au.error == b'write: No such device' and 'drain' not in q2.events('drain')
    assert len(q2.written) == 2 * 512 and len(q2.v.calls('fw_read')) == 2  # it stopped there
    assert [e[2:] for e in q2.pcm_log if e[0] == 'recover'] == [(-ENODEV, 1)]


@pytest.mark.parametrize('end', [None, 600])  # librespot's sound going on, or ending as the quit comes
def test_a_quit_ends_spotify_s_sink_without_a_drain(q2, end):
    q2.stdin(sound=plan(end=end and q2.t0 + end))
    q2.press(b'v' + bytes([40]), 200)
    q2.press(b'q', 600)
    assert sink(q2, BT, '80') == 0
    assert q2.au.gain == curve(40) and 'drain' not in q2.events('drain') and SINK_SOCK not in q2.files


def test_spotify_s_sink_without_a_device_exits_1(q2):
    q2.busy[BT] = 60000
    assert sink(q2, BT, '50') == 1 and not q2.threads and SINK_SOCK not in q2.files


def test_a_volume_key_leaves_an_output_that_applies_its_own_volume_alone(q2):
    q2.stdin(sound=plan())
    q2.press(b'v' + bytes([40]), 200)
    q2.press(b'q', 600)
    assert sink(q2, BT, 'h80') == 0
    assert q2.au.gain == 65536


def test_an_output_lost_under_the_sink_ends_it_without_a_drain(q2):
    q2.stdin(sound=plan(lost=q2.t0 + 700))
    assert sink(q2) == 0
    assert q2.au.error == b'write: No such device' and not q2.events('drain') and SINK_SOCK not in q2.files


# The sound thread on its own
def writer(q2, data, gain=65536):
    q2.stdin(data)
    q2.au.pcm, q2.au.gain = 0x6600, gain
    return q2.writer_alone()


def test_the_writer_resumes_partial_writes_recovers_an_underrun_and_waits_out_no_progress(q2):
    sound = pcm(1024)
    q2.write_answers = [128, -EPIPE, 0, 512]
    assert writer(q2, sound.tobytes()) == 0
    assert q2.written == sound  # every frame once, in order
    assert [e[2:] for e in q2.pcm_log if e[0] == 'recover'] == [(-EPIPE, 1)]  # quietly
    order = [name for name, _ in q2.v.calls() if name in ('fw_snd_pcm_writei', 'fw_usleep')]
    assert order[3] == 'fw_usleep' and order.count('fw_usleep') == 1  # once, after the write that took nothing
    (us,) = [us for _, us in q2.sleeps]
    assert 0 < us < 512 * 1_000_000 // 48000  # shorter than a chunk's sound, about 11 ms
    assert q2.au.done == 1 and not q2.au.error


def test_an_underrun_that_recovery_does_not_cure_ends_a_sink(q2):
    q2.write_answers = [-EPIPE, -EPIPE]
    assert writer(q2, pcm(1024).tobytes()) == 0
    assert q2.au.error == b'write: Broken pipe' and q2.au.done and not q2.written


def test_a_short_last_block_plays_and_half_a_frame_does_not(q2):
    sound = pcm(700)
    writer(q2, sound.tobytes() + b'\x01\x02')
    assert q2.written == sound


def test_the_gain_scales_every_sample_down_and_never_wraps(q2):
    sound = pcm(1024)
    writer(q2, sound.tobytes(), gain=curve(99))
    assert q2.written == array('h', [s * curve(99) >> 16 for s in sound])
