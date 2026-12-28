"""Check the DSE room responses, routing and reconstructed peaks.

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
    loader = patch/'room_loader.c'
    extra = ['-DDSE_ROOMS', loader] if loader.is_file() else []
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


def intersample(process, rate, speaker, room):
    # Phase a quarter-rate tone at the louder ear halfway between samples.
    # Taper both ends so neither a click nor truncation sets the peak.
    n = np.arange(rate)
    wave = .1*np.sin(.5*np.pi*np.minimum(1, np.minimum(n, rate-1-n)*2.4/rate))**2
    x = np.zeros((rate, 2))
    x[:, speaker] = wave*np.cos(.5*np.pi*n)
    i = rate//8*4
    y = process(x, rate, room)[i:i+128].T.reshape(2, -1, 4).mean(axis=1)
    z = y[:, 0] - 1j*y[:, 1]
    amp = z[np.argmax(abs(z))]
    x[:, speaker] = wave*np.cos(.5*np.pi*n + np.pi/4 - np.angle(amp))*1.065/abs(amp)
    # A following software volume can already provide the headroom.
    raw = process(x, rate, room, cut=.5)
    assert np.max(abs(raw)) < 10**(-1/20) and true_peak_db(raw) > .4
    if room >= 3:
        # Keep the detector input identical. Scaling the stimulus can move
        # quiet FFT bins across the silence floor of the adaptive return.
        assert np.array_equal(process(x, rate, room, cut=.25), raw)
    else:
        assert np.array_equal(raw, 4*process(x/4, rate, room))
    y = process(x, rate, room)
    db = true_peak_db(y)
    assert -1.1 < db <= -.999, (rate, room, speaker, db)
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
    assert np.all(variation < (.33, .6, .4)), (rate, variation)

    # Octave averages can hide comb filtering. Check unsmoothed treble
    # and the lower-mid level at both edges of an equal-power pan.
    high = (f >= 6200) & (f < 11500)
    body = (f >= 250) & (f < 380)
    centre = levels[:, 0]/2
    assert np.std(10*np.log10(centre[high])) < 1.5, rate
    for speaker in np.hsplit(h, 2):
        power = np.sum(abs(speaker)**2, axis=1)
        ripple = np.std(10*np.log10(power[high]))
        change = 10*np.log10(power[body].sum()/centre[body].sum())
        assert ripple < 2.6 and abs(change) < 2, (rate, ripple, change)

    # Matching pans alone can copy a deep centre notch to both sides.
    # Compare sustained notes with the broad midrange level of the centre.
    reference = levels[(f >= 500) & (f < 8000), 0].mean()
    notes = 10*np.log10(levels[(f >= 1100) & (f < 1800), 0]/reference)
    assert np.sqrt(np.mean(notes**2)) < .6 and max(abs(notes)) < 2.75, rate

    # Same input power all the way across the stage. Compare the sum of
    # both ears with the centre, including sustained notes within the band.
    for lo, hi in [(820, 1100), (1100, 1800), (1800, 2200), (2200, 4200)]:
        left, right = np.hsplit(h[(f >= lo) & (f < hi)], 2)
        centre = np.sum(abs(left+right)**2, axis=1)/2
        for angle in np.linspace(0, np.pi/2, 9):
            ears = np.cos(angle)*left + np.sin(angle)*right
            power = np.sum(abs(ears)**2, axis=1)
            change = 10*np.log10(power.sum()/centre.sum())
            assert abs(change) < .22, (rate, lo, angle, change)
            rms = np.sqrt(np.mean((10*np.log10(power/centre))**2))
            assert rms < (.45 if lo == 1100 else .75), (rate, lo, angle, rms)

    # Narrow room modes can disappear in the broadband average. Check both
    # a phantom centre and two independent speakers at one sixth of an octave.
    low = bands(np.column_stack((abs(mid)**2, abs(h)**2)), 6, -29)[:22]  # 35–397 Hz
    centre, left, right = np.hsplit(low, 3)
    stereo = left + right
    assert np.ptp(10*np.log10(centre.sum(axis=1))) < 1.2, rate
    assert np.all(left[:, 0] > left[:, 1]) and np.all(right[:, 1] > right[:, 0]), rate
    for pair in (centre, stereo):
        assert np.max(abs(10*np.log10(pair[:, 0]/pair[:, 1]))) < .5, rate
    mirror = 10*np.log10(left[:, 0]*right[:, 0]/(left[:, 1]*right[:, 1]))
    assert max(abs(mirror)) < .85, (rate, mirror)

    # Keep stereo bass audible and check the lead in individual voice bands.
    use = (f >= 120) & (f < 250)
    centre, difference, _ = levels[use].sum(axis=0)
    assert -6 < 10*np.log10(difference/centre) < -3, rate

    # Measure energy-weighted group delay relative to the direct peak.
    # Multiplying by time before the FFT avoids unwrapping phase at nulls.
    ms = (np.arange(len(x)) - np.argmax(abs(x[:, 0]))) * 1000/rate
    moment = np.fft.rfft(x * ms[:, None], 131072, axis=0)
    for sign, source in [(1, mid), (-1, side)]:
        timed = moment[:, :2] + sign*moment[:, 2:]
        for lo, hi in [(35, 120), (120, 250), (250, 440)]:
            use = (f >= lo) & (f < hi)
            delay = np.vdot(source[use], timed[use]).real / np.sum(abs(source[use])**2)
            assert 0 < delay < 9, (rate, sign, lo, delay)

    l, r = bands(abs(mid)**2, 3, -3).T
    balance = 10*np.log10(l/r)
    assert max(abs(balance)) < .6, (rate, balance)

    # The level advantage at the near ear should mirror across hard pans.
    ll, lr, rl, rr = (10*np.log10(bands(abs(h)**2, 3, 0))).T
    mismatch = np.sqrt(np.mean(((ll-lr) - (rr-rl))**2))
    assert mismatch < .4, (rate, mismatch)

    # Retain the magnitude of the pan cue as well as its symmetry.
    for lo, hi, lower, upper in [(1100, 1800, 5, 7), (3500, 8000, 8, 12), (8000, 13000, 8, 12)]:
        ll, lr, rl, rr = np.sum(abs(h[(f >= lo) & (f < hi)])**2, axis=0)
        ild = 10*np.log10([ll/lr, rr/rl])
        assert np.all((ild > lower) & (ild < upper)), (rate, lo, ild)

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
    for hz in (63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 1000, 2000, 4000, 8000):
        band = (hz/np.sqrt(2), hz*np.sqrt(2))
        sos = signal.butter(3, band, 'bandpass', fs=rate, output='sos')
        y = signal.sosfiltfilt(sos, padded, axis=0)[2200+direct:-2200]
        energy = np.cumsum(np.sum(y*y, axis=1)[::-1])[::-1]
        decay = 10*np.log10(energy/energy[0])
        i = np.flatnonzero((decay <= -5) & (decay > -25))
        times.append(-60 / np.polyfit(i/rate, decay[i], 1)[0])
    # Calypso, measured with the same octave filters, time origin and fit.
    reference = np.array([.347, .325, .303, .243, .207, .202, .211, .202, .171,
                          .149, .131, .111, .096, .092])
    assert np.all(abs(times - reference) < [.035]*5 + [.020]*9), (rate, times)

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

        # Check how those first reflections are distributed within 2–15 ms.
        split = direct + int(np.ceil(.007*rate))
        assert power[edges[0]:split].sum() > .25*e[1], (rate, db)

    # A single strong echo can disappear in a band average or a centre sum.
    bright = filtered(1000, 8000).reshape(len(x), 2, 2)
    power = (bright**2).sum(axis=2)
    peaks = power[edges[0]:edges[1]].max(axis=0) / power[:edges[0]].max(axis=0)
    assert np.all(10*np.log10(peaks) < -17), (rate, peaks)

    # Treble envelopes should still arrive sooner at the nearer ear.
    # Use the two speakers separately and allow up to 1 ms of lag.
    treble = filtered(3500, 8000)[:edges[3]]
    for sign, speaker in zip((1, -1), np.hsplit(treble, 2)):
        left, right = abs(signal.hilbert(speaker, axis=0)).T
        middle, span = len(left)-1, rate//1000
        cc = signal.correlate(right, left, method='fft')[middle-span:middle+span+1]
        lag = np.argmax(cc)-span
        rho = cc.max()/np.sqrt((left@left)*(right@right))
        assert 0 < sign*lag < .0005*rate and rho > .62, (rate, lag, rho)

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


def room_tone(process, rate):
    # Pink noise through 115% Smart Width and Low Dynamics.
    # Compare against the same stereo input with all effects off. A single
    # level offset cancels in the bass-to-treble ratio across both ears.
    rng = np.random.default_rng(72219)
    f = np.fft.rfftfreq(5*rate, 1/rate)
    spectrum = np.fft.rfft(rng.normal(size=(5*rate, 3)), axis=0)
    spectrum /= np.sqrt(np.maximum(f, 30))[:, None]
    spectrum[(f < 20) | (f > 20000)] = 0
    a, b, c = np.fft.irfft(spectrum, axis=0).T
    flags = (18 << 3) | 256 | (1 << 9)

    def balance(samples):
        f, power = signal.welch(samples[rate:], rate, axis=0, nperseg=8192)
        low = power[(f >= 120) & (f < 250)].sum()
        high = power[(f >= 4000) & (f < 12000)].sum()
        return 10*np.log10(low/high)

    for x, limit in [(np.column_stack((a, a)), 1.), (np.column_stack((.8*a+.6*b, .8*a+.6*c)), 1.),
                     (np.column_stack((b, c)), 2.4)]:
        x *= .06 / x.std()
        delta = balance(process(x, rate, 1, flags)) - balance(x)
        assert abs(delta) < limit, (rate, delta)

    # Same pan sweep through those controls. Repeat a one-second
    # waveform so the measured part contains a full, settled response.
    rng = np.random.default_rng(3313)
    spectrum = np.fft.rfft(rng.normal(size=rate))
    spectrum[:1100] = spectrum[1800:] = 0
    x = np.tile(np.fft.irfft(spectrum), 2)[:, None]
    x *= .08/x.std()
    power = []
    for angle in np.linspace(0, np.pi/2, 9):
        ears = process(x*[np.cos(angle), np.sin(angle)], rate, 1, flags)[rate:]
        power.append(np.sum(ears.astype(float)**2))
    change = 10*np.log10(np.array(power)/power[4])
    assert max(abs(change)) < .15, (rate, change)


def ambience(process, rate):
    # Three bursts of a centred source with independent, fading returns.
    base = 44100 if rate % 44100 == 0 else 48000
    block = 2048 * (rate//base)
    n = round(1.38*rate/block)*block
    t = np.arange(n)/rate % .46
    noise = np.random.default_rng(9911).normal(0, .06, (n, 3))
    mono, stereo = noise[:, :1], noise[:, 1:]
    hit = mono*(t < .055)[:, None]
    decay = (np.exp(-11*np.maximum(0, t-.018))*(t > .018))[:, None]
    wet = hit + .5*stereo*decay
    if rate == base:
        # Neither a static backing nor a wide, panned or delayed dry
        # source should cause any departure from the fixed response.
        delay = np.column_stack((mono, np.roll(mono, rate//2500)))
        for x in (hit+.15*stereo, stereo*decay, mono*[.41, 1]*decay, delay*decay):
            err = abs(process(x, rate, 1) - reference(x, rate, 1)).max()
            assert err < 1e-6, (rate, err)

    # Recover the response to one impulse near a partition boundary,
    # subtracting the tail already in flight. No change to the direct
    # sound, the first reflections, the bass or the distant decay.
    pulse = np.zeros((block + rate//12, 2))
    pulse[block - 200*(rate//base)] = .4
    before = process(pulse, rate, 1)
    ms = (np.arange(len(before)) - np.argmax(abs(before[:, 0]))) * 1000/rate

    def probe(prefix, flags=0):
        x = np.vstack((prefix, pulse))
        y = process(x, rate, 1, flags)
        assert abs(y - process(x, rate, 1, flags, block=1024)).max() < 1e-6
        x[n:] = 0
        after = y[n:] - process(x, rate, 1, flags)[n:]
        assert abs((after-before)[(ms < 11) | (ms > 43)]).max() < 1e-6

        def change(corner, kind, region):
            filt = signal.butter(3, corner, kind, fs=rate, output='sos')
            def energy(data):
                return np.sum(signal.sosfiltfilt(filt, data, axis=0)[region]**2)
            return 10*np.log10(energy(after)/energy(before))

        assert abs(change(240, 'lowpass', slice(None))) < .02
        return change([1200, 8000], 'bandpass', (ms >= 16) & (ms < 34))

    db = probe(wet)
    assert -3.1 < db < -1.7, (rate, db)
    # A changing stereo backing with no decays. Only Smart Width above
    # 100% should add room to the centred pulse that follows it.
    level = np.tile(np.repeat([.14, .32, .50, .30], block//4), n//block)
    dry = mono + (level * stereo[:, 0])[:, None] * [1, -1]
    smart = (18 << 3) | 256  # 115%
    db = probe(dry, smart)
    assert 1.3 < db < 2.1, (rate, db)
    if rate == base:
        assert abs(probe(dry)) < .01
        assert probe(wet, smart) < -1.5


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
    # Guide settings. Keep the original shelf in DSE 1.0. A single
    # amplitude pan or pure difference must stay in place in X.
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
        for x in (side, mono + .3*side, mono - side):
            assert np.array_equal(process(x, rate, 1, flags | dyn), process(x, rate, 1, dyn))

    # A short delay can pan a sound even at equal left and right levels.
    rng = np.random.default_rng(322)
    f = np.fft.rfftfreq(rate, 1/rate)
    wave = np.fft.irfft(np.fft.rfft(rng.normal(size=rate))/np.sqrt(np.maximum(f, 40)))
    wave *= .034/wave.std()
    for frames in (3, 16, 24, 32):
        pair = np.column_stack((wave, np.roll(wave, round(rate*frames/48000))))
        assert abs(added(pair, 1, 0)) < .12, (rate, frames)

    # Separate one panned tone from narrow stereo in another band.
    # Read both ears at the exact source frequencies after settling.
    def tone(hz):
        return .035*np.sin(2*np.pi*hz*t)[:, None]

    for hz in (400, 1400):
        for pan, bed in ((hz, 9500), (9500, hz)):
            x = tone(pan)*[1.6, .4] + tone(bed) + .35*tone(bed+214)*[1, -1]
            plain = process(x, rate, 1)[-rate//2:]
            wide = process(x, rate, 1, flags)[-rate//2:]
            for freq, lo, hi in [(pan, -.1, .1), (bed+214, 1, 1.35)]:
                wave = np.exp(2j*np.pi*freq*t[:len(plain)])
                gain = 10*np.log10(np.sum(abs(wave@wide)**2) / np.sum(abs(wave@plain)**2))
                assert lo < gain < hi, (rate, pan, freq, gain)

    steady = slice(-rate//4, None)
    delta = process(side, rate, 1)[steady]
    # A centred line with vibrato. Subtract the same line on its own
    # to measure what happens to a separate 2 kHz stereo component.
    p = 2*np.pi*180*t + .55*np.sin(2*np.pi*5*t)
    voice = .052*np.cos(4*p) + .043*np.sin(6*p) + .025*np.sin(10*p)
    centre = np.column_stack((voice, voice))
    dry = process(centre, rate, 1)
    assert np.array_equal(process(centre, rate, 1, flags), dry)
    for bias, lo, hi in ((0, .61, .65), (.7, -.05, .05), (-.7, -.05, .05)):
        line = centre * [1+bias, 1-bias]
        # The shelf is linear while the detector stays in the same state.
        a = process(line + .12*side, rate, 1, flags)[steady]
        b = process(line, rate, 1, flags)[steady]
        assert lo < 10*np.log10(np.sum((a-b)**2)/np.sum((.12*delta)**2)) < hi
    for hz, lo, hi in ((60, 0, .02), (10000, 1.15, 1.22)):
        outside = .1 * np.sin(2 * np.pi * hz * t)[:, None] * [1, -1]
        assert lo < added(outside, 0, low) < hi
        assert abs(added(outside, 1, low)) < .001


def field_response(process, rate, room):
    # Measure the adaptive stage itself. Two separate hard pans do not
    # add up to the response to an instrument panned to the centre.
    factor = rate//44100
    base = rate//factor
    x = np.zeros((rate//2, 2), dtype='f')
    at = rate//10 + 43
    x[at, 0] = .3
    width = (18 << 3) | 256  # 115%, Smart
    flags = width | (1 << 9)  # Dynamics Low
    left, right, centre = (process(v, rate, room, flags) for v in (x, x[:, ::-1], x+x[:, ::-1]))
    near = np.argmax(abs(left[:, 0]))
    far = near + (11 if base == 44100 else 12)*factor
    assert np.argmax(abs(left[:, 1])) == np.argmax(abs(right[:, 0])) == far
    assert np.argmax(abs(right[:, 1])) == near and np.all(np.argmax(abs(centre), axis=0) == near)
    if factor == 1:
        assert near-at == (1427 if base == 44100 else 1428)
        # An unrelated backing must not change a held centre or its decay.
        # Swap the backing's polarity and average to cancel its own response.
        # Leave Dynamics off so the onset cannot lift the direct sound.
        t = np.arange(rate)/rate
        held = np.sin(2*np.pi*1800*t) + np.sin(2*np.pi*3770*t)
        voice = .04*held[:, None] * [1, 1]
        bed = .06*np.sin(2*np.pi*6000*t) * ((t > .25) & (t < .65))
        side = bed[:, None] * [1, -1]
        alone, a, b = (process(v, rate, room, width) for v in (voice, voice+side, voice-side))
        assert np.max(abs((a+b)*.5-alone)) < 1e-6

        # Check narrow cancellations at either ear, including between the
        # frequency bins used to fit the room. Use a linear centre impulse.
        mono = process(x+x[:, ::-1], rate, room)
        l, r = np.fft.rfft(mono, n=rate, axis=0)[250:10001].T
        assert np.max(abs((l-r)/(l+r))) < (.25 if room == 3 else .23)

        # Both ends of the delay search, a pan, and a deliberately narrow
        # stereo mix. Compare the settled side energy with Smart Width off.
        a, b = np.random.default_rng(3204).normal(0, .05, (2, rate//2))
        for r, detail in [(a, False), (.75*a, False), (-a, False),
                          (np.roll(a, rate//200), False), (np.roll(a, -(rate//200)), False),
                          (.5*a+.7*b, True)]:
            stereo = np.column_stack((a, r))
            plain, smart = (process(stereo, rate, room, f)[rate//4:] for f in (0, width))
            if detail:
                side = [np.sum((y[:, 0]-y[:, 1])**2) for y in (plain, smart)]
                assert 1.10 < side[1]/side[0] < 1.33
            else:
                assert np.max(abs(plain-smart)) < 1e-6
    sos = signal.butter(3, (480, 3500), 'bandpass', fs=rate, output='sos')
    split = near + round(.0025*rate)
    targets = (12.3, 10.1, 10.1) if room == 3 else (16.35, 12.8, 13.3)
    for y, target in zip((centre, left, right), targets):
        z = signal.sosfiltfilt(sos, y, axis=0)
        ratio = 10*np.log10(np.sum(z[:split]**2)/np.sum(z[split:]**2))
        assert abs(ratio-target) < .75, (rate, ratio)
    if rate == 48000:
        # Every long partition must carry its own upper bins and preserve
        # the measured waveform after the input gains have been applied.
        name = 'field' if room == 3 else 'studio'
        wet = np.fromfile(ASSETS/f'{name}-room-48000.wav', '<f4', offset=56).reshape(-1, 4)
        for start in range(2048, len(wet), 2048):
            a = wet[start:start+2048]
            i = near-20+start
            b = np.column_stack((left[i:i+2048], right[i:i+2048]))
            assert np.corrcoef(a.ravel(), b.ravel())[0, 1] > .999, start


def studio(process, rate):
    delay = 1428 if rate == 48000 else 1427
    width = (18 << 3) | 256

    def render(x, dynamics=1):
        return process(x, rate, 4, width | (dynamics << 9))[delay:]

    # Reverse the backing under an unchanged centre. The half-sum and
    # half-difference reveal a dip that a stereo average can conceal.
    rng = np.random.default_rng(1173)
    n = rate*4
    freq = np.fft.rfftfreq(n, 1/rate)
    pink = np.fft.rfft(rng.normal(size=(2, n)))/np.sqrt(np.maximum(freq, 18))
    a, b = np.fft.irfft(pink)
    mid, side = a*.035/a.std(), b*.0175/b.std()
    x = np.column_stack((mid+side, mid-side))
    left, right = render(x), render(x[:, ::-1])
    centre = np.column_stack((mid, mid))

    def transfer(y, source, hz):
        cut = slice(rate//2, 7*rate//2)
        f, psd = signal.welch(y[cut], rate, nperseg=16384, axis=0)
        _, ref = signal.welch(source[cut], rate, nperseg=16384, axis=0)
        band = (f > hz*2**(-1/6)) & (f <= hz*2**(1/6))
        return 10*np.log10(psd[band].sum(axis=0)/ref[band].sum(axis=0))

    mono = render(centre)
    tilt = transfer(mono, centre, 50) - transfer(mono, centre, 1587)
    vocal = transfer(.5*(left+right), centre, 1587)
    backing = transfer(.5*(left-right), np.column_stack((side, -side)), 1587)
    assert np.max(abs(tilt)) < .6, (rate, tilt)
    assert np.max(abs(backing-vocal)) < .7, (rate, backing-vocal)

    # A kick under two held notes. Compare the first 10 ms, then check
    # the detector has let go and the bed is back at its original level.
    t = np.arange(2*rate)/rate
    u = np.maximum(t-1, 0)
    kick = .18*np.exp(-25*u)*np.sin(2*np.pi*(68*u + 1.7*(1-np.exp(-94*u))))
    bed = .045*(np.cos(2*np.pi*630*t) + np.sin(2*np.pi*1587*t))
    x = np.column_stack((bed+kick, bed+kick))
    off, low, high = (render(x, i) for i in range(3))
    hit = slice(rate, rate+rate//100)
    peaks = [np.max(abs(y[hit])) for y in (off, low, high)]
    assert 1.05*peaks[0] < peaks[1] < peaks[2]/1.05 < 1.32*peaks[0], (rate, peaks)
    for start in (rate//2, rate+rate//10):
        steady = slice(start, start+rate//10)
        assert np.max(abs(off[steady]-high[steady])) < .0001


def check(process, old=None):
    rng = np.random.default_rng(129)
    for rate in RATES[:2]:
        a, b = [np.fromfile(ASSETS/f'{name}-{rate}.wav', '<f4', offset=56).reshape(-1, 4)
                for name in ROOMS]
        peaks = np.argmax(abs(a), axis=0)
        assert a.shape == b.shape and np.array_equal(peaks, np.argmax(abs(b), axis=0))
        direct = peaks[0] + (2*rate + 999)//1000
        # Only the common minimum-phase voicing reaches the centred
        # arrival. Check its shape and level at each ear.
        def centre(h):
            h = h[:direct].astype(float)
            return h[:, :2] + h[:, 2:]
        x, y = centre(a), centre(b)
        p, q = (np.sum(v*v, axis=0) for v in (x, y))
        assert np.all(np.sum(x*y, axis=0)/np.sqrt(p*q) > .998)
        assert np.all(abs(10*np.log10(q/p)) < .1)
        late = peaks[0] + 80*rate//1000
        # Pin the arrival and every early reflection after the pan fit.
        early_hash = {44100: 'd2a0ba7a48025b2867cb1dd300bdf80b503c22899b10a15a35e26f38e8833663',
                      48000: 'a9d5467359f3edbbd0f7e8ef4c14c68e3aa378bb2760e8fbfdb7ee56ad3fb0d7'}
        assert sha256(b[:late].tobytes()).hexdigest() == early_hash[rate]
        room_balance(b, rate, late)
        room_decay(b, rate, peaks[0])

        room_tone(process, rate)
        smart_width(process, rate)
        studio(process, rate)
        for speaker in (0, 1):
            for room in (1, 2, 3, 4):
                intersample(process, rate, speaker, room)

    for rate in RATES:
        for room in (3, 4):
            field_response(process, rate, room)
        ambience(process, rate)
        dynamics(process, rate)
        # Separate L and R impulses, including both full decays. Exercise every
        # resampler phase and partition boundary with a stereo noise signal.
        n = rate*4//5 + 37
        impulses = np.zeros((2*n, 2), dtype='f')
        impulses[0, 0] = impulses[n, 1] = .5
        noise = rng.uniform(-.1, .1, (n, 2)).astype('f')
        # Both rooms share the true-peak path and have separate front and room queues.
        hot = np.pad(60*noise[:rate//8], ((0, rate//20), (0, 0)))
        flags = (11 << 3) | 256 | (2 << 9)
        for room in (3, 4):
            y = process(hot, rate, room, flags)
            assert np.array_equal(y, process(hot, rate, room, flags, block=1024))
            assert true_peak_db(y) <= -.99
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
