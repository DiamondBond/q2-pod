"""DSE 1.0 and DSE X. Compare the stereo stage with independent FIRs.

Run python3 test/rooms.py with NumPy and SciPy. An optional argument is the
patch directory from the unmodified release for a bitwise DSE 1.0 comparison.
"""
import ctypes as C
from functools import cache
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
from scipy import signal


ROOT = Path(__file__).resolve().parents[1]
ROOMS = ('surround', 'room-x')
ASSETS = ROOT/'assets/surround'
RATES = (44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000)
DRIVER = r'''
#include "peq.h"
long long now_ns(void) { return 0; }
int run(float *x, unsigned n, int rate, int id, int flags) {
    stereo_dsp d;
    stereo_reset(&d, rate);
    int setting = FEED_SURROUND | flags;
#ifdef DSE_ROOMS
    d.room = room_prepare(room_key(rate, id));
    if (!d.room) return 0;
    setting |= id << ROOM_SHIFT;
#endif
    unsigned sizes[] = {1, 511, 17, 1024, 4037, 4096, 177, 2048, 3};
    for (unsigned i = 0; n; ++i) {
        unsigned m = sizes[i % (sizeof sizes / sizeof *sizes)];
        if (m > n) m = n;
        stereo_run(&d, x, m, setting);
        n -= m;
        x += 2 * m;
    }
    int ok = d.room != 0;
    free(d.room);
    return ok;
}
'''


def compile_filter(folder, baseline=None):
    patch = baseline or ROOT/'patch'
    lib = folder/('old.so' if baseline else 'rooms.so')
    extra = [] if baseline else ['-DDSE_ROOMS', patch/'room_loader.c']
    subprocess.run(['cc', '-O2', '-shared', '-fPIC', '-ffp-contract=off', '-DPEQ_HOST',
                    f'-DPEQ_ROOT="{folder}"', '-I', patch, *extra, patch/'stereo.c',
                    patch/'surround.c', patch/'crossfeed.c', '-xc', '-', '-lm', '-pthread',
                    '-o', lib], input=DRIVER, text=True, check=True)
    run = C.CDLL(str(lib)).run
    run.argtypes = [np.ctypeslib.ndpointer(np.float32, ndim=2, flags='C_CONTIGUOUS')] + [C.c_int]*4

    def process(x, rate, room, flags=0):
        y = np.array(x, dtype=np.float32, order='C', copy=True)
        assert run(y, len(y), rate, room, flags)
        return y
    return process


@cache
def halfband(rate, edge, k):
    h = signal.remez(4*k-1, [0, edge, rate/2-edge, rate/2], [1, 0], fs=rate, grid_density=64)
    h[::2] /= 2*h[::2].sum()
    h[1::2] = 0
    h[2*k-1] = .5
    return np.r_[0., h]  # align the centre with the even samples


def reference(x, rate, room):
    base = 44100 if rate % 44100 == 0 else 48000
    stages = [(2*base, 20000, 48 if base == 44100 else 28), (176400, 23000, 9),
              (352800, 23000, 5)][:int(np.log2(rate//base))]
    h = np.fromfile(ASSETS/f'{ROOMS[room]}-{base}.wav', '<f4', offset=56).astype(float).reshape(-1, 4)
    h *= .5012 * 44100/base
    ll, lr, rl, rr = np.argmax(abs(h), axis=0)
    assert ll < lr and rr < rl
    delay = (ll+rr+1)//2
    low = x.astype(float)
    if stages:
        h[delay, (0, 3)] -= 1
    for stage in reversed(stages):
        low = signal.upfirdn(halfband(*stage), low, down=2, axis=0)
    # Sum the two speakers at each ear using full, unpartitioned convolutions.
    y = np.column_stack([sum(signal.fftconvolve(low[:, s], h[:, 2*s+ear]) for s in (0, 1))
                         for ear in (0, 1)])
    for stage in stages:
        y = signal.upfirdn(2*halfband(*stage), y, up=2, axis=0)
        delay = 2*delay + 4*stage[2]
    y = y[:len(x)]
    if stages:
        y[delay:] += x[:-delay]
    return y


def smart_width(process, rate):
    # Guide settings. Neither a lone tone nor pure side is a centred lead.
    flags = (18 << 3) | 256  # 115%, Smart
    low = 1 << 9
    t = np.arange(rate) / rate
    lead = .1 * np.sin(2 * np.pi * 2000 * t)
    mono = np.column_stack((lead, lead))
    assert np.array_equal(process(mono, rate, 1, flags | low), process(mono, rate, 1, low))

    def added(x, room, dyn):
        a = process(x, rate, room, flags | dyn)[-rate//4:].astype(float)
        b = process(x, rate, room, dyn)[-rate//4:].astype(float)
        return 10 * np.log10(np.sum(a*a) / np.sum(b*b))

    side = mono * [1, -1]
    for dyn in (0, low):
        assert 1.20 < added(side, 0, dyn) < 1.22
        assert 1.20 < added(side, 1, dyn) < 1.22
    # A stationary tone keeps the fixed shelf.
    narrow = mono + .3 * side
    steady = slice(-rate//4, None)
    narrow_out = process(narrow, rate, 1, flags)[steady]
    plain = process(mono, rate, 1)[steady]
    delta = process(side, rate, 1)[steady]
    assert np.max(abs(narrow_out - plain - .3 * 1.15 * delta)) < .0005
    # A centred line with vibrato. Subtract the same line on its own
    # to measure what happens to a separate 2 kHz stereo component.
    p = 2*np.pi*180*t + .55*np.sin(2*np.pi*5*t)
    voice = .052*np.cos(4*p) + .043*np.sin(6*p) + .025*np.sin(10*p)
    centre = np.column_stack((voice, voice))
    dry = process(centre, rate, 1)
    assert np.array_equal(process(centre, rate, 1, flags), dry)
    for bias, lo, hi in ((0, .61, .65), (.7, 1.20, 1.22), (-.7, 1.20, 1.22)):
        line = centre * [1+bias, 1-bias]
        # The shelf is linear while the detector stays in the same state.
        a = process(line + .12*side, rate, 1, flags)[steady]
        b = process(line, rate, 1, flags)[steady]
        assert lo < 10*np.log10(np.sum((a-b)**2)/np.sum((.12*delta)**2)) < hi
    for hz, lo, hi in ((60, 0, .02), (10000, 1.15, 1.22)):
        outside = .1 * np.sin(2 * np.pi * hz * t)[:, None] * [1, -1]
        assert lo < added(outside, 1, low) < hi


def check(process, old=None):
    rng = np.random.default_rng(129)
    for rate in RATES[:2]:
        a, b = [np.fromfile(ASSETS/f'{name}-{rate}.wav', '<f4', offset=56).reshape(-1, 4)
                for name in ROOMS]
        peaks = np.argmax(abs(a), axis=0)
        assert a.shape == b.shape and np.array_equal(peaks, np.argmax(abs(b), axis=0))
        direct = peaks[0] + (2*rate + 999)//1000
        assert a[:direct].tobytes() == b[:direct].tobytes()
        # Check all four paths together before any stereo cancellation.
        def bass(x):
            f = np.fft.rfftfreq(65536, 1/rate)
            return np.sum(abs(np.fft.rfft(x, 65536, axis=0)[f <= 250])**2)
        assert bass(b - a) < 1e-6 * bass(a)
        late = peaks[0] + 80*rate//1000

        # Check centred vocals and the stereo difference separately.
        voice = signal.butter(4, (480, 3250), 'bandpass', fs=rate, output='sos')

        def centre(x):
            ears = np.pad(x[:, :2] + x[:, 2:], ((3072, 3072), (0, 0)))
            return signal.sosfiltfilt(voice, ears, axis=0)[3072:-3072]

        def late_db(ears):
            return 10 * np.log10(np.sum(ears[late:]**2) / np.sum(ears[:late]**2))

        assert -.2 < late_db(centre(b)) - late_db(centre(a)) < .8
        classic, room = (x[:, :2] - x[:, 2:] for x in (a, b))
        assert 1.7 < late_db(room) - late_db(classic) < 1.8

        # A broadband cut can pass the total while also thinning the mids.
        f = np.fft.rfftfreq(65536, 1/rate)

        def bands(x, ranges):
            power = abs(np.fft.rfft(x, 65536, axis=0))**2
            return np.array([power[(f >= lo) & (f < hi)].sum() for lo, hi in ranges])

        def side_bands(x):
            return bands(x, ((500, 3500), (4000, 17500)))

        # A centred input. Check the ear difference against the sum in
        # the adjusted interval, with the treble above the cut as a control.
        start = peaks[0] + (15*rate + 999)//1000
        left, right = (b[start:late, :2] + b[start:late, 2:]).T
        ranges = ((600, 3500), (5000, 12000))
        voice_db, treble_db = 10 * np.log10(bands(left-right, ranges) / bands(left+right, ranges))
        assert -.2 < voice_db < -.05 and .6 < treble_db < .7

        early = slice(peaks[0] + (45*rate + 999)//1000, late)
        mids, highs = 10 * np.log10(side_bands(room[early]) / side_bands(classic[early]))
        assert -.4 < mids < .6 and .2 < highs < 1.2
        mids, highs = 10 * np.log10(side_bands(room[late:]) / side_bands(classic[late:]))
        assert .85 < mids < 1 and 2.2 < highs < 2.5

        # Match the lower-mid side decay to 1.0 without losing the wider room above it.
        low = ((500, 1500), (2300, 3500), (1000, 4000))
        body, upper, vocal = 10 * np.log10(bands(room[late:], low) / bands(classic[late:], low))
        assert abs(body) < .05 and 1.4 < upper < 1.6 and 1.85 < vocal < 2
        # The gentler centre trim must leave more of the body than a side-sized cut.
        def centre_body(x):
            return bands(x[late:, :2] + x[late:, 2:], ((480, 950),))[0]

        assert .25 < 10 * np.log10(centre_body(b) / centre_body(a)) < .45
        smart_width(process, rate)

    for rate in RATES:
        # Separate L and R impulses, including both full decays. Exercise every
        # resampler phase and partition boundary with a stereo noise signal.
        n = rate*4//5 + 37
        impulses = np.zeros((2*n, 2), dtype='f')
        impulses[0, 0] = impulses[n, 1] = .5
        noise = rng.uniform(-.1, .1, (n, 2)).astype('f')
        errors = []
        for room in range(len(ROOMS)):
            worst = 0.
            for x in (impulses, noise):
                y = process(x, rate, room)
                err = abs(y-reference(x, rate, room)).max()
                assert err < 1e-6, (rate, room, err)
                worst = max(worst, err)
                if old and not room:
                    assert y.tobytes() == old(x, rate, 0).tobytes(), rate
            errors.append(f'{worst:.2g}')
            # Exercise the linked limiter above both ceilings. Below the ceiling
            # the impulse and noise comparisons already check the unscaled return.
            peak = np.max(abs(process(noise*40, rate, room)))
            assert abs(peak - (.98 if room else 1)) < 1e-6, (rate, room, peak)
        if old:
            for flags in (0, (10 << 3) | 256 | (2 << 9)):
                loud = noise*25
                assert process(loud, rate, 0, flags).tobytes() == old(loud, rate, 0, flags).tobytes()
        print(rate, 'peak error', *errors, 'DSE 1.0 bit-exact' if old else '', flush=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder/'etc').symlink_to(ASSETS)
        check(compile_filter(folder), compile_filter(folder, Path(sys.argv[1])) if len(sys.argv) > 1 else None)
