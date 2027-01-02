#!/usr/bin/env python3
"""Run the MIPS Bluetooth encoder and receiver paths.

Usage: python test/bluealsa.py BUILD_DIRECTORY (requires the existing Unicorn).
"""
import pathlib, struct, subprocess, sys
from unicorn import UC_HOOK_CODE, UC_HOOK_INTR
from unicorn.mips_const import *
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'tools'))
from build import BLUEALSA, BLUEALSA_APLAY, BT_DROP, BT_DROP_HANDLER, BT_PCM_CALLERS, BT_SILENCE_SAMPLES, bt_silence
from mips import call, machine, read, stub_calls, word


def check_drop(raw, queued, caller=None):
    u = machine(raw, 0x1000000)
    pcm, transport, state, stop = 0x1000000, 0x1000200, 0x1000400, 0x1000600
    word(u, pcm, transport)
    word(u, pcm + 4, transport + 0x50)
    word(u, state + 0x1c, 48000 * 300)  # the previous track's pacing clock
    word(u, state + 0x30, 100)
    fifo = [queued]
    locked = [False]
    signals, flushes = [], []
    def hook(u, address, size, _):
        if address == 0x414620:  # stock DROP repoll
            u.emu_stop()
            return
        if address == 0x414098:  # stock nonblocking io_pcm_flush
            assert u.reg_read(UC_MIPS_REG_A0) == pcm
            batch = min(fifo[0], 32768)
            fifo[0] -= batch
            flushes.append((batch, locked[0]))
            u.reg_write(UC_MIPS_REG_V0, batch // 2)
        elif address == 0x40b718:  # stock send_signal
            assert u.reg_read(UC_MIPS_REG_A0) == transport + 0x50
            assert not locked[0]
            signals.append(u.reg_read(UC_MIPS_REG_A1))
            u.reg_write(UC_MIPS_REG_V0, 0)
        elif address in (0x430670, 0x430380):  # PCM fd mutex
            assert u.reg_read(UC_MIPS_REG_A0) == pcm + 0xc
            assert locked[0] == (address == 0x430380)
            locked[0] = address == 0x430670
            u.reg_write(UC_MIPS_REG_V0, 0)
        else:
            return
        u.reg_write(UC_MIPS_REG_PC, u.reg_read(UC_MIPS_REG_RA))
    u.hook_add(UC_HOOK_CODE, hook)
    saved = (UC_MIPS_REG_S0, UC_MIPS_REG_S1, UC_MIPS_REG_S2, UC_MIPS_REG_S7)
    for i, register in enumerate(saved): u.reg_write(register, 0xabcd0000 + i)
    stack = 0x100ff00
    u.reg_write(UC_MIPS_REG_SP, stack)
    u.reg_write(UC_MIPS_REG_A0, pcm)
    u.reg_write(UC_MIPS_REG_RA, stop)
    u.emu_start(BT_DROP, stop, count=1000)
    assert u.reg_read(UC_MIPS_REG_PC) == stop
    assert u.reg_read(UC_MIPS_REG_V0) == 0 and u.reg_read(UC_MIPS_REG_SP) == stack
    assert [u.reg_read(r) for r in saved] == [0xabcd0000 + i for i in range(len(saved))]
    assert signals == [6]
    empty_at_ack = fifo[0] == 0 and all(held for _, held in flushes)
    # New track data is written after the acknowledged DROP, before the encoder
    # finally handles it. The stock handler wrongly discards these samples.
    fifo[0] = 4096
    flush_count = len(flushes)
    u.reg_write(UC_MIPS_REG_S1, pcm)
    u.reg_write(UC_MIPS_REG_S2, state)
    if caller:
        address, offset = caller
        word(u, stack + 0x54, address)
        buffer = 0x1001000
        if offset is not None:
            ffb = state + offset
            for off, value in ((0, buffer), (4, buffer+128), (8, 1024), (12, 2)):
                word(u, ffb+off, value)
            u.reg_write(UC_MIPS_REG_S6, buffer+128)
            u.reg_write(UC_MIPS_REG_S5, 960)
        else:
            word(u, stack+0x40, 0)  # caller's base offset, saved s4
            word(u, stack+0x4c, 128)  # caller's partial byte offset, saved s7
            word(u, stack+0x48, 224)  # caller's remaining samples, saved s6
            u.reg_write(UC_MIPS_REG_S6, buffer+128)
            u.reg_write(UC_MIPS_REG_S5, 224)
    u.emu_start(BT_DROP_HANDLER, 0x41461c, count=1000)
    rewound = True
    if caller:
        rewound = u.reg_read(UC_MIPS_REG_S6) == buffer
        if offset is not None:
            rewound &= read(u, ffb+4)==buffer and u.reg_read(UC_MIPS_REG_S5)==1024
            rewound &= read(u, ffb)==buffer and read(u, ffb+8)==1024 and read(u, ffb+12)==2
        else:
            rewound &= read(u, stack+0x4c)==0 and read(u, stack+0x48)==256 and u.reg_read(UC_MIPS_REG_S5)==256
    # Stock repolls at 0x414620; stop before the imported cancellation function.
    return empty_at_ack and fifo[0] == 4096 and len(flushes) == flush_count and read(u, state + 0x1c) == 0 and read(u, state + 0x30) == 0xffffffff and rewound


def silence_machine(raw):
    """io_poll_and_read_pcm under Unicorn, poll and io_pcm_read scripted: call(poll result, ...)."""
    u = machine(raw, 0x1000000)
    io, pcm, transport, buffer, stop = 0x1000000, 0x1000100, 0x1000300, 0x1001000, 0x100f000
    word(u, pcm + 4, transport)
    log = {}
    def signed(v): return v - (1 << 32 if v >> 31 else 0)
    def hook(u, address, size, _):
        if address == 0x430780:  # poll(fds, 2, timeout): a signal first, if scripted
            log['timeout'] = signed(u.reg_read(UC_MIPS_REG_A2))
            log.setdefault('timeouts', []).append(log['timeout'])
            signal = log.pop('signal', None)
            u.mem_write(u.reg_read(UC_MIPS_REG_A0) + 6, struct.pack('<H', signal is not None))
            u.reg_write(UC_MIPS_REG_V0, 1 if signal is not None else log['poll'])
            if signal is not None: log['next'] = signal
        elif address == 0x40b7a4:  # the transport's signal read
            word(u, u.reg_read(UC_MIPS_REG_A1), log.pop('next'))
        elif address == 0x41412c:  # io_pcm_read
            u.reg_write(UC_MIPS_REG_V0, log['got'])
        elif address == 0x42ff50:  # pthread_cond_signal: Drain's waiter woken, under the mutex it waits with
            log['drained'] = log.get('held')
        elif address in (0x430670, 0x430380):
            assert u.reg_read(UC_MIPS_REG_A0) == pcm + 0x60
            log['held'] = address == 0x430670
        elif address == 0x42fee0:  # clock_gettime: asrsync_init
            log['asrs'] = True
        elif address not in (0x430aa0, 0x40c780):  # setcancelstate, pcm active
            return
        u.reg_write(UC_MIPS_REG_PC, u.reg_read(UC_MIPS_REG_RA))
    u.hook_add(UC_HOOK_CODE, hook)
    def call(poll, timeout=-1, frames=1, samples=256, got=64, width=2, signal=None):
        log.clear()
        log.update(poll=poll, got=got, **({'signal': signal} if signal is not None else {}))
        word(u, io + 0x30, timeout)
        word(u, io + 0x1c, frames)
        u.mem_write(pcm + 0x2a, struct.pack('<H', width << 8 | width * 8))
        u.mem_write(buffer, b'\xff' * 2048)
        for register, value in ((UC_MIPS_REG_SP, 0x100e000), (UC_MIPS_REG_A0, io), (UC_MIPS_REG_A1, pcm),
                                (UC_MIPS_REG_A2, buffer), (UC_MIPS_REG_A3, samples), (UC_MIPS_REG_RA, stop)):
            u.reg_write(register, value)
        u.emu_start(0x4145b0, stop, count=20000)
        assert not log.get('held')
        log['timeout_after'] = signed(read(u, io + 0x30))
        log['zeroed'] = bytes(u.mem_read(buffer, 2048)).index(b'\xff')
        return signed(u.reg_read(UC_MIPS_REG_V0))
    return u, call, log


def check_silence(stock, raw):
    """Drain's timeout, or PAUSE's 100 ms, after real PCM fills silence (stock sends nothing), later
    polls don't wait, real PCM ends it, and with the budget spent or none armed it behaves as stock."""
    _, call, log = silence_machine(stock)
    assert call(1) == 64 and call(0, timeout=100) == 0, 'stock: Drain timeout returns nothing'
    # (the scripted second poll then returns 0, which a real unbounded one wouldn't)
    assert call(0, signal=3) == 0 and log['timeouts'] == [-1, -1], 'stock: PAUSE polls again without a timeout'
    u, call, log = silence_machine(raw)
    quiet = bt_silence()[1]['quiet']
    assert call(1) == 64 and log['timeout'] == -1 and read(u, quiet) == BT_SILENCE_SAMPLES, 'no idle wait'
    assert call(0, timeout=100) == 256 and log['timeout'] == 100 and log['drained'], "Drain's timeout fills"
    assert log['timeout_after'] == -1 and log['zeroed'] == 512, '256 S16 samples, waiter woken'
    assert call(0, frames=0) == 256 and log['timeout'] == 0 and log.get('asrs'), 'filling: no wait, pacing starts'
    assert call(0, width=4) == 256 and log['zeroed'] == 1024, 'S32 (LDAC): 4 bytes a sample'
    assert read(u, quiet) == BT_SILENCE_SAMPLES - 768
    assert call(1, got=0) == 0 and read(u, quiet) == BT_SILENCE_SAMPLES - 768, 'PCM closed: no re-arm'
    word(u, quiet, 100)
    assert call(0) == 256 and read(u, quiet) == 0, 'the budget runs out'
    assert call(1) == 64 and log['timeout'] == -1 and read(u, quiet) == BT_SILENCE_SAMPLES
    assert call(1) == 64 and log['timeout'] == -1, 'real PCM ends the fill'
    assert call(0, signal=3) == 256 and log['timeouts'] == [-1, 100], 'PAUSE (a skip): 100 ms, then the fill'
    assert call(1) == 64
    word(u, quiet, 0)
    assert call(0, timeout=100) == 0 and log['drained'] and log['timeout_after'] == -1, 'no budget: drain as stock'


def pause_flow(raw, steps, profile=1, reverse=False, control_reverse=False):
    """Run the PCM controller, manager and socket acquisition. Only the manager advances the timer."""
    t, main, worker = 0x1000000, 77, 99
    pcm, enc = (t+624, t+208) if control_reverse else (t+448, t+80)
    u = machine(raw, t)
    for offset, value in ((28, profile), (64, 10), (136, worker), (264, main), (340, 3), (344, 4),
                          (412, 2), (660, 12 if reverse else -1), (808, 0x40ab10)):
        word(u, t+offset, value)
    for offset, value in ((0, t), (4, enc), (8, 1), (36, 11), (40, 1)):
        word(u, pcm+offset, value)
    word(u, 0x4415ec, main)  # config.main_thread
    word(u, 0x4415f4, 5000)  # --keep-alive=5
    events, pending, locks, fd = [], [], set(), 11
    def stub(at, a, b, c, d):
        if at == 0x430590:  # g_io_channel_read_chars
            u.mem_write(b, step.encode())
            word(u, d, len(step))
            return 1
        if at == 0x430950:
            return int(u.mem_read(a, c) != u.mem_read(b, c))
        if at == 0x4302c0:
            events.append(bytes(u.mem_read(b, 8)).split(b'\0')[0].decode())
            return 1
        if at == 0x430670:
            assert a not in locks
            locks.add(a)
        elif at == 0x430380:
            locks.remove(a)
        elif at == 0x430040:  # command to the manager
            assert a == 4 and read(u, b) == 2
            pending.append(2)
            return 4
        elif at == 0x430780:  # poll the manager pipe
            assert read(u, a) == 3 and b == 1
            if c == 5000:
                events.append('timeout')
                if step == 'refresh' and events.count('timeout') == 1:
                    pending.append(2)
                u.mem_write(a+6, b'\0\0')
                return 0
            if c == 0:
                assert {t+40, t+460, t+636} <= locks
            elif not pending:
                pending.append(0)  # terminate after the check
            u.mem_write(a+6, struct.pack('<H', bool(pending)))
            return int(bool(pending))
        elif at == 0x4301b0:
            word(u, b, pending.pop(0))
            return 4
        elif at == 0x40b50c:  # the manager joins the workers and releases the transport
            assert not locks and read(u, t+400) == 1
            events.append('release')
            word(u, t+400, 0)
            word(u, t+136, main)
            if step != 'retained':
                word(u, t+64, -1)
        elif at == 0x40ab10:  # A2DP Acquire
            assert t+40 in locks and read(u, pcm+40) == 1
            events.append('acquire')
            if events.count('acquire') == 1 and 'retry' in steps:
                return -1
            word(u, t+64, 42)
            return 42
        elif at == 0x40cca0:
            events.append('start')
            word(u, t+136, worker)
        elif at == 0x40c584:
            events.append('stop')
        elif at == 0x40ca9c:
            events.append('drain')
        return 0
    stub_calls(u, (0x430590, 0x430950, 0x4302c0, 0x430670, 0x430380, 0x430040, 0x430780, 0x4301b0,
                   0x40b50c, 0x40ab10, 0x40cca0, 0x40c584, 0x40ca9c, 0x40b718, 0x40b47c, 0x430af0,
                   0x4300b0, 0x4308a0), stub)
    for step in steps.split():
        if step in ('expire', 'refresh', 'retained'):
            args = 0x40be04, t
        elif step in ('idle', 'active'):
            args = 0x40cec8, t, 2 if step == 'active' else 0
        elif step == 'retry':
            assert read(u, pcm+40) == 0
            continue
        elif step == 'close':  # the player's end: its socket goes, active stays as it was
            word(u, pcm+36, fd := -1)
            pending.append(2)
            continue
        else:
            args = 0x40dd78, 123, 1, pcm
        call(u, *args, sp=t+0xc000, done=t+0xf000, count=5000)
        assert not locks and read(u, pcm+36) == fd % (1 << 32)
    return events


def check_pause(stock, patched):
    long_pause = 'Pause expire Resume'
    restart = ['OK', 'timeout', 'release', 'acquire', 'OK', 'start']
    assert pause_flow(stock, long_pause) == ['OK', 'OK']
    assert pause_flow(patched, 'Pause expire idle Resume active ' + long_pause + ' idle active') == restart * 2
    assert pause_flow(patched, 'Pause Resume expire Drain') == ['OK', 'OK', 'timeout', 'drain', 'OK']
    assert pause_flow(patched, 'Pause refresh Drain Resume') == ['OK', 'timeout', 'timeout', 'release',
                                                                 'OK', 'acquire', 'OK']
    assert pause_flow(patched, 'Pause retained Resume') == ['OK', 'timeout', 'release', 'start', 'OK']
    assert pause_flow(patched, long_pause + ' retry Resume') == ['OK', 'timeout', 'release', 'acquire',
                                                               'Invalid', 'acquire', 'OK']
    for raw in (stock, patched):  # a queue's end closes the PCM without a Pause
        assert pause_flow(raw, 'close expire') == ['timeout', 'release']
    assert pause_flow(patched, long_pause, reverse=True) == ['OK', 'timeout', 'OK']
    assert pause_flow(patched, long_pause, control_reverse=True) == ['OK', 'OK']
    for profile in (2, 8):  # A2DP sink and SCO
        assert pause_flow(patched, long_pause, profile) == ['OK', 'OK']
    assert pause_flow(patched, 'idle') == ['stop']
    print('Bluetooth pause: short, expired, delayed Idle, retries and reverse channel passed.')


def transport(raw, state, fd=10):
    """An A2DP source's transport, its encoder in this state: the machine, and what the calls of names below were given."""
    t, u, calls = 0x1000000, machine(raw, 0x1000000), []
    for offset, value in ((28, 1), (64, fd), (80, t), (80 + 52, state), (80 + 56, 99), (80 + 64, -1), (208, t), (208 + 64, -1), (448, t), (452, t + 80)):
        word(u, t + offset, value)
    word(u, 0x4415ec, 77)  # config.main_thread
    u.reg_write(UC_MIPS_REG_SP, t + 0xc000)
    names = {0x430670: 'lock', 0x430380: 'unlock', 0x42ff50: 'signal', 0x4307e0: 'wait', 0x4301d0: 'sleep', 0x40b718: 'sync', 0x40b8f0: 'unref', 0x40c5e8: 'release'}
    return t, u, calls, names


def draining(raw, state):
    """Drain of a PCM whose encoder is in this state: the calls it makes."""
    t, u, calls, names = transport(raw, state)
    stub_calls(u, names, lambda at, a, b, *_: calls.append((names[at], a - t) if names[at] != 'sleep' else 'sleep') or 0)
    assert call(u, 0x40ca9c, t + 448, sp=t + 0xc000, done=t + 0xf000, count=1000) == 0
    return calls


def ending(raw, thread):
    """The end of a transport's thread: the calls it makes, each with the thread's state then."""
    t, u, calls, names = transport(raw, 2)
    word(u, t + thread + 52, 2)
    stub_calls(u, names, lambda at, a, b, *_: calls.append((names[at], a - t, read(u, t + thread + 52))) or 0)
    call(u, 0x40cf10, t + thread, sp=t + 0xc000, done=t + 0xf000, count=1000)
    return calls


def opening(raw, *states, fd=10):
    """Open's wait for the encoder, whose state each wait moves on: whether it goes on to play, how often it waited and whether it let the socket go (None: it
    waits for ever)."""
    t, u, calls, names = transport(raw, states[0], fd)
    states, sp, waits, held, ended = list(states[1:]), t + 0xc000, [0], [0], []
    def stub(at, a, b, *_):
        name = names[at]
        if name in ('lock', 'unlock'):
            assert a == t + 80 + 28 and held[0] == (name == 'unlock')
            held[0] = name == 'lock'
        elif name in ('wait', 'sleep'):
            assert held[0] == (name == 'wait') and (name == 'wait' or a == 10000)
            waits[0] += 1
            if states: word(u, t + 80 + 52, states.pop(0))
            elif name == 'wait': u.emu_stop()
        else:
            assert (name, a, held[0]) == ('release', t, 0)
        calls.append(name)
        return 0
    stub_calls(u, names, stub)
    def out(u, address, size, _):
        ended.append(address == 0x40db84)
        u.emu_stop()
    for address in 0x40db84, 0x40dcf8: u.hook_add(UC_HOOK_CODE, out, None, address, address)
    for register, value in ((UC_MIPS_REG_S0, sp + 32), (UC_MIPS_REG_S6, t + 80), (UC_MIPS_REG_S7, t + 80 + 28)):
        u.reg_write(register, value)
    u.emu_start(0x40db3c, 0, count=200000)
    if not ended: return None
    assert not held[0] and (u.reg_read(UC_MIPS_REG_S0), u.reg_read(UC_MIPS_REG_SP)) == (sp + 32, sp)
    return ended[0], waits[0], 'release' in calls


def check_waits(stock, patched):
    """Drain and Open end once no encoder is left to end them, and wait for one that runs as stock does."""
    drain, encoder, decoder = 448 + 0x60, 80, 208
    waited = [('lock', drain), ('sync', encoder), ('wait', 448 + 0x78), ('unlock', drain), 'sleep']
    assert draining(stock, 2) == draining(patched, 2) == draining(stock, 0) == waited
    assert draining(patched, 0) == [c for c in waited if c[0] != 'wait']
    for thread in encoder, decoder:
        end = [('lock', thread + 28, 2), ('signal', thread + 0x50, 0), ('unlock', thread + 28, 0), ('unref', 0, 0)]
        assert ending(stock, thread) == end
        woken = [('lock', drain, 0), ('signal', 448 + 0x78, 0), ('unlock', drain, 0)] if thread == encoder else []
        assert ending(patched, thread) == end[:3] + woken + end[3:]
    for states in (2,), (1, 2), (0, 1, 2), (0,) * 100 + (1,) * 100 + (2,):  # a start of 2 s
        assert opening(stock, *states) == opening(patched, *states) == (True, len(states) - 1, False)
    for states, waits in ((1, 0), 1), ((0, 1, 1, 0), 3), ((0,), 2500), ((1,), 2500):  # a failed set-up, and an encoder that never comes
        assert opening(stock, *states) is None and opening(patched, *states) == (False, waits, True)
    late = (0,) * 2499 + (1,)  # set-up starts with one poll left
    assert opening(patched, *late, 2) == (True, 2500, False)
    assert opening(patched, *late, 1, 2) == (False, 2500, True)
    assert opening(stock, 0, fd=-1) is None and opening(patched, 0, fd=-1) == (False, 0, True)
    assert opening(stock, 3) == opening(patched, 3) == (False, 0, False)
    print('Bluetooth Drain and Open: neither waits for an encoder that ended or never came.')


def aac_packets(raw):
    """Run the AAC loop from aacEncEncode's result through the RTP writes and frame count."""
    u = machine(raw, 0x1000000)
    stack, transport, packet = 0x1008000, 0x1001000, 0x1002000
    u.reg_write(UC_MIPS_REG_SP, stack)
    word(u, transport + 0x48, 512)  # MTU
    u.mem_write(packet, b'\x80\x60')
    # Start at sequence 65533, 48 kHz PCM, 90 kHz RTP clock. Each encode consumes 1024 stereo frames.
    for off, value in ((0x2b8, 65533 << 16), (0x2c0, 48000), (0x2c4, 90000), (0x30c, 2048),
                       (0x328, packet), (0x334, 1), (0x358, packet + 12), (0x35c, packet),
                       (0x36c, transport), (0x374, 2)):
        word(u, stack + off, value)
    packets = []
    def answer(address, a, b, c, d):
        if address == 0x42fee0:  # clock_gettime
            u.mem_write(b, struct.pack('<II', ms // 1000, ms % 1000 * 1000000))
        elif address == 0x413cf4:  # io_bt_write
            packets.append(struct.unpack('!BHI', u.mem_read(b + 1, 7)))
            return c
        return 0  # pacing and memmove (only the header matters)
    stub_calls(u, (0x42fee0, 0x413cf4, 0x403900, 0x430810), answer)
    for ms, size in ((10000, 400), (10021, 400), (70021, 600), (70042, 400), (73042, 400), (73063, 400)):
        word(u, stack + 0x308, size)  # first frame after a minute's gap needs two packets
        u.emu_start(0x417594, 0x417518, count=2000)
        assert u.reg_read(UC_MIPS_REG_PC) == 0x417518
    return packets


def receiver(raw, device, fail=None, frames=24000, fd=9):
    """bluealsa-aplay's worker through two writes, an idle timeout and two resumes."""
    worker, name, pcm, data, sp = 0x1000000, 0x1000200, 0x1000300, 0x1000400, 0x100e000
    u = machine(raw, worker)
    u.reg_write(UC_MIPS_REG_SP, sp)
    u.reg_write(UC_MIPS_REG_S7, worker)
    word(u, 0x4199dc, name)
    u.mem_write(name, device + b'\0')
    u.mem_write(worker + 274, b'\2')
    word(u, worker + 276, 48000)
    word(u, sp + 504, 960)  # stereo S16
    word(u, sp + 508, 2)
    word(u, sp + 544, 2)
    word(u, sp + 580, 0x420000)
    word(u, sp + 608, 2)
    packet = bytes(range(240)) * 8
    u.mem_write(data, packet)
    events = []

    def call(address, a0, a1, a2, a3):
        nonlocal incoming
        if address == 0x405a0c:  # open, configure and prepare
            assert (a0, a1, a3) == (worker + 320, name, 2)
            if busy: return -1
            word(u, a0, pcm)
        elif address == 0x4092d0:  # snd_pcm_get_params
            assert (a0, a1, a2) == (pcm, sp + 524, sp + 536)
            word(u, a1, frames)
            word(u, a2, 480)
        elif address == 0x409060:  # snd_pcm_frames_to_bytes
            assert (a0, a1) == (pcm, frames)
            return frames * 4
        elif address == 0x4093a0:  # snd_pcm_writei
            assert a0 == pcm
            if a1 == data:
                assert a2 == 480 and u.mem_read(a1, a2 * 4) == packet
                events.append('write')
            else:
                assert a2 == frames and not any(u.mem_read(a1, a2 * 4))
                events.append('silence')
            return a2
        elif address == 0x409550:  # poll
            assert (a0, a1) == (sp + 512, 1)
            if not read(u, worker + 320):
                assert a2 == 0xffffffff  # idle, blocked until the next samples
                u.emu_stop()
            else:
                assert a2 == 500
                return int(incoming)
        elif address == 0x409280:  # read before timeout
            assert incoming and (a1, a2) == (data, len(packet))
            incoming = False
            return a2
        elif address == 0x409020:  # snd_pcm_close
            assert a0 == pcm
            events.append('close')
        elif address == 0x4096d0:  # strcmp
            assert a0 == name and u.mem_read(a1, 10) == b'plug:hw:0\0'
            return int(device != b'plug:hw:0')
        return 0

    def syscall(u, interrupt, _):
        nr, a0, a1, a2 = (u.reg_read(r) for r in (UC_MIPS_REG_V0, UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2))
        assert interrupt == 17
        if nr == 4005:
            assert u.mem_read(a0, 18) == b'/dev/shanling_dac\0' and a1 == 2
            events.append('open fd')
        elif nr == 4054:
            assert (a0, a1) == (fd, 0xc0044d1f)
            events.append({1: 'mute', 0: 'release'}[read(u, a2)])
        else:
            assert nr == 4006 and a0 == fd
            events.append('close fd')
        u.reg_write(UC_MIPS_REG_A3, int(nr == fail))
        u.reg_write(UC_MIPS_REG_V0, 5 if nr == fail else fd if nr == 4005 else 0)

    stub_calls(u, (0x405a0c, 0x4092d0, 0x409060, 0x4093a0, 0x4095a0, 0x4096f0, 0x409550, 0x409280,
                   0x409020, 0x4096d0), call)
    u.hook_add(UC_HOOK_INTR, syscall)
    for busy in (False, True, False, False):
        incoming = True
        word(u, sp + 496, data)
        word(u, sp + 500, data + len(packet))
        before = events.copy()
        u.emu_start(0x406b14, 0x406b54, count=1000)
        if busy:
            assert u.reg_read(UC_MIPS_REG_PC) == 0x406b54 and events == before
            continue
        assert u.reg_read(UC_MIPS_REG_PC) == 0x409550
        assert read(u, worker + 320) == 0 and u.reg_read(UC_MIPS_REG_SP) == sp
    return events


def check_receiver(stock, patched):
    jack = b'plug:hw:0'
    plain = ['write', 'write', 'close'] * 3
    assert receiver(stock, jack) == receiver(patched, b'plug:hw:1') == plain
    play = ['write', 'write', 'open fd', 'mute', 'close']
    resume = ['release', 'close fd'] + play
    assert receiver(patched, jack) == receiver(patched, jack, frames=32768, fd=0) == play + (['silence'] + resume) * 2
    assert receiver(patched, jack, frames=32769) == play + resume * 2
    assert receiver(patched, jack, 4005) == ['write', 'write', 'open fd', 'close'] * 3
    assert receiver(patched, jack, 4054) == ['write', 'write', 'open fd', 'mute', 'close fd', 'close'] * 3
    print("Bluetooth Receive Audio: mute on idle, resume on silence, retries and USB passed.")


def rtp(raw, start, register, length, sources, kind=96):
    """What a receiver's read of its packet's RTP header, a jal at start, gives for one of length bytes: where the sound starts, from the
    packet's own start, or None. kind: the payload type; stock takes 96 on."""
    u = machine(raw, 0x1000000)
    packet = 0x1001000
    u.mem_write(packet, bytes([0x80 | sources, kind]) + bytes(length))
    for r, value in ((UC_MIPS_REG_SP, 0x100f000), (UC_MIPS_REG_A0, packet), (UC_MIPS_REG_A1, packet), (UC_MIPS_REG_S1, packet), (register, length)):
        u.reg_write(r, value)
    stub_calls(u, [0x403890], lambda *_: 0)  # the log
    u.emu_start(start, start + 8, count=1000)
    assert u.reg_read(UC_MIPS_REG_PC) == start + 8 and u.reg_read(register) == length and u.reg_read(UC_MIPS_REG_SP) == 0x100f000
    return u.reg_read(UC_MIPS_REG_V0) - packet if u.reg_read(UC_MIPS_REG_V0) else None


def aac_room(raw, parts, mtu=672):
    """The AAC receiver over the parts of frames (length, whether its marker ends the frame), as (each frame given to the decoder, the
    buffer's size then), and whether it logged anything."""
    u = machine(raw, 0x1000000)
    sp, transport, packet, heap = 0x1008000, 0x1000000, 0x1001000, 0x2000000
    u.mem_map(heap, 0x40000)
    frames, logged, left = [], [], list(parts)
    def stub(at, a, b, c, d):
        if at == 0x414468:  # the read of a packet
            if not left:
                u.emu_stop()
                return 0
            n, last = left.pop(0)
            u.mem_write(packet, bytes([0x80, 96 | last << 7]) + bytes(10) + bytes([len(left) & 255]) * (n - 12))
            return n
        if at == 0x42ff60:  # realloc
            new = heap if a != heap else heap + 0x20000
            u.mem_write(new, bytes(u.mem_read(a, 0x10000)))
            return new
        if at == 0x430430: u.mem_write(a, bytes(u.mem_read(b, c)))  # memcpy
        if at == 0x4307a0: frames.append((bytes(u.mem_read(read(u, b), read(u, c))), read(u, sp + 0x310)))  # aacDecoder_Fill, refused: the frame goes
        if at == 0x403890: logged.append(a)
        return {0x40c780: 1, 0x4307a0: 1}.get(at, a)
    stub_calls(u, [0x414468, 0x42ff60, 0x430430, 0x4307a0, 0x403890, 0x40c780, 0x414b14, 0x415d98], stub)
    for offset, value in ((0x308, heap), (0x30c, heap), (0x310, mtu), (0x314, 1), (0x318, packet), (0x31c, packet), (0x320, mtu), (0x324, 1), (0x33c, transport)):
        word(u, sp + offset, value)
    word(u, transport + 0x44, mtu)
    for register, value in ((UC_MIPS_REG_SP, sp), (UC_MIPS_REG_A2, packet), (UC_MIPS_REG_S3, -3 & 0xffffffff), (UC_MIPS_REG_S4, 0), (UC_MIPS_REG_S5, 0x430000)):
        u.reg_write(register, value)
    u.emu_start(0x41694c, 0, count=2_000_000)
    assert not left
    return frames, len([a for a in logged if a == 3]) - len(frames)


def check_packets(stock, patched):
    """A receiver takes the sound of no packet shorter than its header, and the AAC one's buffer has an end."""
    receivers = (0x405edc, UC_MIPS_REG_S2, 1), (0x41697c, UC_MIPS_REG_S0, 0), (0x41871c, UC_MIPS_REG_S5, 0), (0x419948, UC_MIPS_REG_S1, 1)
    for start, register, media in receivers:
        for sources in (0, 1, 15):
            header = 12 + 4 * sources
            for length in (1, 11, 12, header - 1, header, header + 1, 600):
                assert rtp(stock, start, register, length, sources) == header, hex(start)
                assert rtp(patched, start, register, length, sources) == (header if length >= header + media else None), (hex(start), length, sources)
        assert rtp(stock, start, register, 600, 0, 95) is rtp(patched, start, register, 600, 0, 95) is None  # no sound's
    whole = [(600, 1)] * 3 + [(672, 0), (672, 0), (300, 1)] + [(600, 1)]  # one frame in three parts
    unmarked = [(600, 0)] * 8  # a sender that never sets the marker: each is a frame from the third on
    endless = [(600, 1)] + [(600, 0)] * 100 + [(600, 1)] * 2
    for parts in whole, unmarked:
        assert aac_room(patched, parts) == aac_room(stock, parts)
    frames, errors = aac_room(patched, whole)
    assert [len(f) for f, _ in frames] == [588, 588, 588, 660 + 660 + 288, 588] and not errors
    (frames, errors), (grown, _) = aac_room(patched, endless), aac_room(stock, endless)
    assert [len(f) for f, _ in frames[::2]] == [588, 588] and max(size for _, size in frames) <= 16384 < max(size for _, size in grown) and not errors
    print('Bluetooth Receive Audio: no sound from a packet shorter than its header, in four codecs, and AAC frames held to 16 KB.')


def check(directory):
    directory = pathlib.Path(directory)
    def extract(name, path=BLUEALSA):
        return subprocess.check_output(['unsquashfs', '-cat', str(directory / name), path])
    check_receiver(extract('stock.squashfs', BLUEALSA_APLAY), extract('rootfs.squashfs', BLUEALSA_APLAY))
    stock, patched = extract('stock.squashfs'), extract('rootfs.squashfs')
    # Execute stock argument construction independently of the reset patch's
    # metadata: it must identify the actual caller's PCM tail, not nearby memory.
    layouts = ((0x406454, 0x220, 0x294), (0x415088, 0x118, 0x14c),
               (0x417418, 0x280, 0x318), (0x4180c0, 0x220, 0x254),
               (0x418c30, 0x220, 0x280), (0x41a6b8, 0x2a0, None))
    for (caller, offset), (start, io, ffb) in zip(BT_PCM_CALLERS, layouts):
        u = machine(stock, 0x1000000)
        stack, buffer = 0x1008000, 0x1001000
        u.reg_write(UC_MIPS_REG_SP, stack)
        if ffb is not None:
            assert ffb-io == offset
            u.mem_write(stack+ffb, struct.pack('<4I', buffer, buffer+128, 1024, 2))
            # The first caller caches data/tail/element-size before this block.
            for register, value in ((UC_MIPS_REG_FP,buffer), (UC_MIPS_REG_A2,buffer+128), (UC_MIPS_REG_T0,2)):
                u.reg_write(register,value)
            want = 960
        else:
            for register, value in ((UC_MIPS_REG_S1,buffer), (UC_MIPS_REG_S7,128), (UC_MIPS_REG_S6,224)):
                u.reg_write(register,value)
            want = 224
        u.emu_start(start, 0x4145b0, count=100)
        assert u.reg_read(UC_MIPS_REG_PC)==0x4145b0, hex(caller)
        assert u.reg_read(UC_MIPS_REG_A0)==stack+io and u.reg_read(UC_MIPS_REG_A2)==buffer+128
        assert u.reg_read(UC_MIPS_REG_A3)==want
    for queued in (0, 4096, 65536):
        assert not check_drop(stock, queued), 'Regression must reproduce against stock'
        assert check_drop(patched, queued), f'DROP lost new-track audio with {queued} old bytes'
    for caller in BT_PCM_CALLERS:
        assert not check_drop(stock, 4096, caller)
        assert check_drop(patched, 4096, caller), f'DROP retained partial PCM for {caller[0]:x}'
    check_silence(stock, patched)
    check_packets(stock, patched)
    check_pause(stock, patched)
    check_waits(stock, patched)
    packets = aac_packets(patched)
    assert packets == aac_packets(stock), 'AAC resume must keep both stock RTP offsets'
    # The minute-long gap crosses the sequence wrap. Its first frame takes two
    # packets with one timestamp. The three-second gap advances both fields again.
    assert [seq for _, seq, _ in packets] == [65534, 65535, 2809, 2810, 2811, 2952, 2953]
    assert [flags for flags, _, _ in packets] == [0xe0, 0xe0, 0x60, 0xe0, 0xe0, 0xe0, 0xe0]
    step = 1024 * 90000 // 48000
    assert [ts for _, _, ts in packets] == [frame * step for frame in (0, 1, 2811, 2811, 2812, 2953, 2954)]
    print('Bluetooth AAC: stock packet numbers and timestamps across two pauses, wrap and a split frame.')
    print("Bluetooth silence: Drain's or PAUSE's 100 ms timeout fills silence until real PCM or the budget ends; stock sends nothing.")
    print('Bluetooth DROP: delayed encoder signal preserves new PCM, flushes all old PCM and resets pacing; stock reproduces the fault.')


if __name__ == '__main__':
    check(sys.argv[1])
