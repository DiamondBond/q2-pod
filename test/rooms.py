"""DSE 1.0 and DSE X. Compare the stereo stage with independent FIRs.

Run python3 test/rooms.py with NumPy and SciPy. An optional argument is the
patch directory from the unmodified release for a bitwise DSE 1.0 comparison.
"""
import ctypes as C
from functools import cache
from hashlib import sha256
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
int run(float *x, unsigned n, int rate, int id, int flags, unsigned block, float cut) {
    stereo_dsp d;
    stereo_reset(&d, rate);
    int setting = FEED_SURROUND | flags;
#ifdef DSE_ROOMS
    d.cut = cut;
    d.room = room_prepare(room_key(rate, id));
    if (!d.room) return 0;
    setting |= id << ROOM_SHIFT;
#endif
    unsigned sizes[] = {1, 511, 17, 1024, 4037, 4096, 177, 2048, 3};
    for (unsigned i = 0; n; ++i) {
        unsigned m = block ? block : sizes[i % (sizeof sizes / sizeof *sizes)];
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
    run.argtypes = [np.ctypeslib.ndpointer(np.float32, ndim=2, flags='C_CONTIGUOUS'),
                    C.c_uint, C.c_int, C.c_int, C.c_int, C.c_uint, C.c_float]

    def process(x, rate, room, flags=0, block=0, cut=0):
        y = np.array(x, dtype=np.float32, order='C', copy=True)
        assert run(y, len(y), rate, room, flags, block, cut)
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
    if room:
        delay = 40*(rate//base) + 128  # attack detector and true-peak lookahead
        y = np.pad(y, ((delay, 0), (0, 0)))[:len(x)]
    return y


def true_peak_db(x):
    # Independent 16x reconstruction with a single long windowed sinc.
    h = signal.firwin(2*16*48+1, 1/16, window=('kaiser', 10))
    y = signal.resample_poly(x.astype(float), 16, 1, axis=0, window=h)
    return 20*np.log10(np.max(abs(y)))


def intersample(process, rate, speaker):
    # Phase a quarter-rate tone at the louder ear halfway between samples.
    # Taper both ends so neither a click nor truncation sets the peak.
    n = np.arange(rate)
    wave = .1*np.sin(.5*np.pi*np.minimum(1, np.minimum(n, rate-1-n)*2.4/rate))**2
    x = np.zeros((rate, 2))
    x[:, speaker] = wave*np.cos(.5*np.pi*n)
    i = rate//8*4
    y = process(x, rate, 1)[i:i+128].T.reshape(2, -1, 4).mean(axis=1)
    z = y[:, 0] - 1j*y[:, 1]
    amp = z[np.argmax(abs(z))]
    x[:, speaker] = wave*np.cos(.5*np.pi*n + np.pi/4 - np.angle(amp))*1.065/abs(amp)
    raw = 4*process(x/4, rate, 1)
    assert np.max(abs(raw)) < 10**(-1/20) and true_peak_db(raw) > .4
    # A following software volume can already provide the headroom.
    assert np.array_equal(process(x, rate, 1, cut=.5), raw)
    y = process(x, rate, 1)
    db = true_peak_db(y)
    assert -1.1 < db <= -.999, (rate, speaker, db)
    # Neither ear should change relative to the other under gain reduction.
    a, b = y[i:i+128], raw[i:i+128]
    assert np.max(abs(a[:, 0]*b[:, 1] - a[:, 1]*b[:, 0])) < 1e-6


def room_balance(x, rate, late):
    # Use octave fractions independent of the generator's auditory filters.
    f = np.fft.rfftfreq(131072, 1/rate)
    h = np.fft.rfft(x.astype(float), 131072, axis=0)

    def bands(power, per_octave, start):
        centres = 1000 * 2**(np.arange(start, 4*per_octave)/per_octave)
        half = 2**(.5/per_octave)
        edges = np.r_[centres[0]/half, centres[centres < 14000]*half]
        bins = np.searchsorted(f, edges)
        return np.array([power[i:j].mean(axis=0) for i, j in zip(bins, bins[1:])])

    # Centred, side and independent speakers, summed in power at the ears.
    mid, side = h[:, :2] + h[:, 2:], h[:, :2] - h[:, 2:]
    levels = np.column_stack([np.sum(abs(y)**2, axis=1) for y in (mid, side, h)])
    variation = (10*np.log10(bands(levels, 6, -6))).std(axis=0)
    assert np.all(variation < (.39, 1.20, .76)), (rate, variation)

    # The level advantage at the near ear should mirror across hard pans.
    ll, lr, rl, rr = (10*np.log10(bands(abs(h)**2, 3, 0))).T
    mismatch = np.sqrt(np.mean(((ll-lr) - (rr-rl))**2))
    assert mismatch < .4, (rate, mismatch)

    # Solid-angle weighted KEMAR diffuse-field coherence, integrated in
    # thirds of an octave from 500 to 12,699 Hz independently of the ERB fit.
    target = np.array([.012, -.155, -.208, -.079, .035, .010, -.033, .007,
                       -.008, -.004, .009, -.006, -.005, -.004, .007])
    # Test each speaker alone, mid, side and both quadrature combinations.
    # Check later cuts too so a balanced onset cannot hide a lopsided decay.
    for ms, limit, balance in [(0, .09, .6), (20, .17, 1.2), (55, .17, 1.2), (105, .17, 1.2)]:
        # A hard cut spreads the retained bass across the much quieter tail.
        samples = x[late + ms*rate//1000:].astype(float)
        fade = round(.012*rate)
        samples[:fade] *= np.sin(np.arange(fade)*np.pi/(2*fade))[:, None]**2
        tail = np.fft.rfft(samples, 131072, axis=0)
        a, b = np.hsplit(tail, 2)
        pairs = np.column_stack((a, b, a+b, a-b, a+1j*b, a-1j*b))
        left, right = pairs[:, ::2], pairs[:, 1::2]
        pl, pr = (bands(abs(ear)**2, 3, -3) for ear in (left, right))
        coherence = bands(left.conj()*right, 3, -3) / np.sqrt(pl*pr)
        error = np.sqrt(np.mean(abs(coherence - target[:, None])**2, axis=0))
        ild = np.sqrt(np.mean((10*np.log10(pl/pr))**2, axis=0))
        assert error.max() < limit and ild.max() < balance, (rate, ms, error, ild)


def room_decay(x, rate, direct):
    # Schroeder backward integration over all four paths. Extrapolate the
    # slope from -5 to -25 dB to the time for a 60 dB drop (T20).
    padded = np.pad(x.astype(float), ((2200, 2200), (0, 0)))
    times = []
    for hz in (500, 1000, 2000, 4000, 8000):
        band = (hz/np.sqrt(2), hz*np.sqrt(2))
        sos = signal.butter(3, band, 'bandpass', fs=rate, output='sos')
        y = signal.sosfiltfilt(sos, padded, axis=0)[2200+direct:-2200]
        energy = np.cumsum(np.sum(y*y, axis=1)[::-1])[::-1]
        decay = 10*np.log10(energy/energy[0])
        i = np.flatnonzero((decay <= -5) & (decay > -25))
        times.append(-60 / np.polyfit(i/rate, decay[i], 1)[0])
    # Calypso, measured with the same octave filters, time origin and fit.
    reference = np.array([.149, .131, .111, .096, .092])
    assert np.max(abs(times - reference)) < .020, (rate, times)

    def filtered(low, high):
        sos = signal.butter(3, (low, high), 'bandpass', fs=rate, output='sos')
        return signal.sosfiltfilt(sos, padded, axis=0)[2200:-2200]

    # Sum each ear before squaring. Test centre and stereo difference
    # separately. The ratios vary with the direct response of the head.
    paths = filtered(480, 3250)
    l, r = np.hsplit(paths, 2)
    edges = direct + np.ceil(rate*np.array([2, 15, 45, 80, 675])/1000).astype(int)
    for ears, target in [(l+r, [-9.8, -16.4, -30.3, -40.8]), (l-r, [-8.2, -18.6, -30.8, -42.3])]:
        power = np.sum(ears**2, axis=1)
        e = np.array([segment.sum() for segment in np.split(power, edges)[:5]])
        db = 10*np.log10(np.r_[e[1:4]/e[0], e[4]/e[:4].sum()])
        assert np.all(abs(db-target) < [3.6, 2, 5.2, 1.5]), (rate, db)

    # A single strong echo can disappear in a band average or a centre sum.
    bright = filtered(1000, 8000).reshape(len(x), 2, 2)
    power = (bright**2).sum(axis=2)
    peaks = power[edges[0]:edges[1]].max(axis=0) / power[:edges[0]].max(axis=0)
    assert np.all(10*np.log10(peaks) < -17), (rate, peaks)

    # Signed interaural correlation at the strongest lag within ±1 ms.
    # A centred lead stays at zero lag. Off-centre timing and level must
    # both move in the direction of the pan.
    l, r = np.hsplit(filtered(500, 1500)[:edges[3]], 2)
    a, b = np.hsplit(filtered(1500, 8000)[:edges[3]], 2)

    def cues(angle):
        left, right = (np.cos(angle)*l + np.sin(angle)*r).T
        p, q = (np.cos(angle)*a + np.sin(angle)*b).T
        ratio = 10*np.log10((p@p)/(q@q))
        middle, span = len(left)-1, rate//1000
        cc = signal.correlate(right, left, method='fft')[middle-span:middle+span+1]
        k = np.argmax(abs(cc))
        return k-span, cc[k]/np.sqrt((left@left)*(right@right)), ratio

    lag, rho, level = np.array([cues(t) for t in np.linspace(0, np.pi/2, 9)]).T
    assert lag[4] == 0 and np.all(np.diff(lag) < 0), (rate, lag)
    assert np.all(np.diff(level) < 0) and max(abs(level+level[::-1])) < .15, (rate, level)
    assert np.all(abs(rho[[0, 4, 8]] - [.758, .928, .765]) < .02), (rate, rho)
    assert abs(cues(-np.pi/4)[1] + .914) < .02


def dynamics(process, rate):
    low, high = 1 << 9, 2 << 9
    smart = (18 << 3) | 256
    t = np.arange(rate//4)/rate
    w = 2*np.pi*t
    # Abrupt and sloped onsets, both sides of a zero crossing, beating
    # notes, harmonics and joins. Compare every frame, including the attack.
    notes = []
    for hz, phase, pan, rise in [(16.35, 0, 1, 0), (20, .6, -.4, .002), (37, 1, 1, .0005),
                                 (80, .41, -1, .001), (110, -2, 1, .005), (250, 0, 1, .00025)]:
        x = .3*np.sin(hz*w+phase)
        if rise:
            x *= np.minimum(1, t/rise)
        notes.append(x[:, None]*[1, pan])
    notes.append(.22*(np.sin(43*w) + np.sin(47*w))[:, None]*[1, .7])
    bass = sum(.21 * .5**k * np.sin(42*(k+1)*w) for k in range(5))
    notes.append(bass[:, None]*[1, -1])
    notes = np.concatenate(notes)
    for width, setting in [(0, high), (smart, low)]:
        assert np.array_equal(process(notes, rate, 1, width | setting),
                              process(notes, rate, 1, width)), rate
    # A bass entrance under steady treble must not re-arm the attack.
    line = .03*np.sin(2000*w)[:, None]*[1, -.3]
    note = (.3*np.sin(53*w)*(t > .08))[:, None]*[1, 1]
    added = process(line+note, rate, 1, high) - process(line, rate, 1, high)
    assert np.max(abs(added - process(note, rate, 1))) < 1e-6, rate
    # A real transient still gets the full linked lift in both channels.
    hit = np.zeros_like(line)
    hit[rate//20] = .3, -.12
    plain = process(hit, rate, 1)
    for setting, gain in [(low, 1.2), (high, 1.4)]:
        assert np.max(abs(process(hit, rate, 1, setting) - gain*plain)) < 1e-6

    # Even when limiting a steady 20 Hz tone, the linked gain should
    # hold across the zero crossings. Allow the initial room decay to end.
    loud = 3*np.sin(2*np.pi*20*np.arange(2*rate)/rate)[:, None]*[1, 1]
    raw = 8*process(loud/8, rate, 1)[-rate//5:]
    limited = process(loud, rate, 1, high)[-rate//5:]
    gain = limited[abs(raw) > .25] / raw[abs(raw) > .25]
    assert .5 < gain.mean() < .8 and np.ptp(gain) < .0001, (rate, gain.mean(), np.ptp(gain))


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
        # Pin all four paths after the tone fit. The late-field adjustment
        # must leave the arrival and every early reflection bit-exact.
        early_hash = {44100: 'ecf2516f8d87679ad0af08d89414d1445a06f1ce3a57f0cfcd9d11de11e7e524',
                      48000: '3a4ef5734c9133a636cb21034ceac7cfef8102214e8a001f22fe4358ed5b8f96'}
        assert sha256(b[:late].tobytes()).hexdigest() == early_hash[rate]
        room_balance(b, rate, late)
        room_decay(b, rate, peaks[0])

        smart_width(process, rate)
        for speaker in (0, 1):
            intersample(process, rate, speaker)

    for rate in RATES:
        dynamics(process, rate)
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
            hot = np.pad(40*noise[:rate//8], ((0, rate//20), (0, 0)))
            limited = process(hot, rate, room)
            peak = np.max(abs(limited))
            if room:
                db = true_peak_db(limited)
                assert peak <= 10**(-1/20) and db <= -.99, (rate, peak, db)
                assert np.max(abs(limited-process(hot, rate, room, block=1024))) < 2e-6
            else:
                assert abs(peak - 1) < 1e-6, (rate, room, peak)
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
