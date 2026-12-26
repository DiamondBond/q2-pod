"""Measurements for the Diamond Sound Engine white paper. See the reproducibility appendix."""
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
import argparse
import ctypes as C
import hashlib
import platform
import subprocess
import tempfile

import numpy as np
import scipy
from scipy import signal
from scipy.optimize import minimize_scalar

import reference as ref

ROOT = Path(__file__).resolve().parents[2]
ROOM = ROOT / 'assets/surround'
ORIGINAL = '123ed706f9fbb2f2e12f762fb84fa9492dfa9fc6:assets/surround/surround-48000.wav'
DEMO = '72a93541884f06c1a935c144665b32db62f674d7:audio/side-street.flac'
WIDTHS = [(p, True) for p in (100, 50, 80, 110, 120, 150)] + [(120, False), (150, False)]
FEEDS = {1: 'Low', 3: 'High'}
SETTINGS = list(product(WIDTHS, range(3), (0, 1, 3, 4)))
FS = 48000
WAV_HASHES = {
    44100: 'f4edf26a5fb2a5ebe5d26da3df3e0bad648f28ebe8a584fd9224d18cfe21cf05',
    48000: '88d15c2513e0dd3e899928e9b0b34b0e7a2a0197bf1d77cc0a2658af5b68b2c9',
}


def local_file(path, revision, digest):
    """Use the local Git history, or the same file from a separate checkout."""
    if path:
        data = path.read_bytes()
    else:
        data = subprocess.check_output(['git', '--no-lazy-fetch', 'show', revision], cwd=ROOT)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'Unexpected input file for {revision}')
    return data


def song(data, rate, excerpt=False):
    cmd = ['ffmpeg', '-v', 'error', '-i', 'pipe:0']
    if excerpt:
        cmd += ['-ss', '3', '-t', '2']
    raw = subprocess.check_output(cmd + ['-f', 'f32le', '-ar', str(rate), '-'], input=data)
    return np.frombuffer(raw, '<f4').reshape(-1, 2)


def compile_player(folder):
    """Drive the real stereo stage. Give the host build a private /etc with both WAVs."""
    (folder / 'etc').symlink_to(ROOM, target_is_directory=True)
    lib = folder / 'stereo.so'
    shim = r'''
#include "surround.c"
unsigned room_bytes(void) { return sizeof(struct surround); }
int measure(float *x, int n, int rate, int percent, int smart, int dyn, int mode, int block) {
    stereo_dsp d;
    stereo_reset(&d, rate);
    int settings = mode | (dyn << DYNAMICS_SHIFT);
    if (percent != 100) {
        settings |= (width_id((percent - 50) / 5) + 1) << WIDTH_SHIFT;
        if (smart) settings |= WIDTH_SMART;
    }
    while (n) {
        int take = n < block ? n : block;
        stereo_run(&d, x, take, settings);
        n -= take;
        x += 2 * take;
    }
    int ok = mode != FEED_SURROUND || d.room != NULL;
    free(d.room);
    return ok;
}
'''
    # Only the converter is needed from the 32-bit player translation unit.
    source = (ROOT / 'patch/peq_player.c').read_text()
    shim += 'static struct { unsigned noise; } cs;\n'
    shim += source[source.index('static float dithered('):source.index('static void cast_put(')]
    shim += 'void convert(float *x, int n) { cs.noise = 0; while (n--) { *x = s16(*x); ++x; } }'
    subprocess.run(['cc', '-O2', '-ffp-contract=off', '-fno-fast-math', '-shared', '-fPIC',
                    '-DPEQ_HOST', f'-DPEQ_ROOT="{folder}"', '-Ipatch', 'patch/stereo.c',
                    'patch/crossfeed.c', '-xc', '-', '-lm', '-o', lib],
                   input=shim, text=True, cwd=ROOT, check=True)
    return lib


def player(lib):
    run = C.CDLL(str(lib)).measure
    run.argtypes = [np.ctypeslib.ndpointer(np.float32, ndim=2, flags='C_CONTIGUOUS')] + [C.c_int] * 7

    def process(x, rate=FS, width=100, smart=True, dynamics=0, mode=0, block=1024):
        y = np.array(x, dtype=np.float32, order='C', copy=True)
        if y.ndim != 2 or y.shape[1] != 2 or block <= 0:
            raise ValueError('Expected stereo frames and a positive block size')
        if not run(y, len(y), rate, width, smart, dynamics, mode, block):
            raise ValueError('Expected stereo input and matching response files')
        if not np.isfinite(y).all():
            raise ValueError('Non-finite output')
        return y.astype(float)

    return process


def stimuli(rate, demo):
    music = song(demo, rate, excerpt=True)
    if music.shape != (2*rate, 2):
        raise ValueError('Expected two seconds of stereo audio')
    rng = np.random.default_rng(1)
    n = int(1.5 * rate)
    hits = np.zeros((n, 2))
    for k, start in enumerate(np.arange(.05, 1.4, .17)):
        i = int(start * rate)
        noise = rng.standard_normal((n-i, 2)) * [1, .3 + .1*k]
        hits[i:] += noise * np.exp(-np.arange(n-i) / rate / .03)[:, None] * .2
    return {'excerpt': music, 'normalised': music / np.abs(music).max(),
            'hits': hits.astype('f'), 'noise': rng.uniform(-1, 1, (2*rate, 2)).astype('f')}


def compare(job):
    lib, rate, name, x = job
    run = player(lib)
    paths = ref.load_paths(rate)
    ramp = rate // 50
    primed = np.pad(x, ((ramp, 0), (0, 0)))
    cold = np.zeros(3)
    settled = 0
    worst, peak = (0, None), 0
    for (width, smart), dyn, mode in SETTINGS:
        feed = FEEDS.get(mode)
        if feed:
            # The player ramps from bypass. The reference starts at the chosen level.
            a = run(x, rate, width, smart, dyn, mode)
            b = ref.engine(x, rate, width, smart, dyn, feed=feed)
            diff = np.abs(a - b)
            cold = np.maximum(cold, [diff[:ramp].max(), diff[ramp:rate].max(), diff[rate:].max()])
            peak = max(peak, np.max(np.abs(a)))
        # Let the ramp finish in silence, then compare every stimulus frame.
        samples, start = (primed, ramp) if feed else (x, 0)
        a = run(samples, rate, width, smart, dyn, mode)
        b = ref.engine(samples, rate, width, smart, dyn, paths if mode == 4 else None, feed)
        error = np.max(np.abs(a[start:] - b[start:]))
        if not np.isfinite(error) or not np.isfinite(cold).all():
            raise ValueError('Non-finite difference')
        if feed:
            settled = max(settled, error)
        if error > worst[0]:
            worst = error, (width, smart, dyn, mode)
        peak = max(peak, np.max(np.abs(a)))
    print(f'{rate} Hz {name:10} {len(SETTINGS)} settings, peak {peak:.9g}, '
          f'max abs error {worst[0]:.9g} at {worst[1]}', flush=True)
    return worst[0], peak, settled, *cold


def matrix(lib, demo, jobs):
    tasks = [(lib, rate, name, x) for rate in (44100, FS)
             for name, x in stimuli(rate, demo).items()]
    if jobs == 1:
        results = list(map(compare, tasks))
    else:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            results = list(pool.map(compare, tasks))
    error, peak, settled, ramp, tail, late = np.max(results, axis=0)
    print(f'{len(tasks) * len(SETTINGS)} comparisons, max abs error {error:.9g}, peak {peak:.9g}')
    print(f'Crossfeed max abs error after 20 ms of silence {settled:.9g}')
    print(f'Crossfeed without silence: first 20 ms {ramp:.9g}, 20 ms to 1 s {tail:.9g}, '
          f'from 1 s {late:.9g}')
    if peak > 1:
        raise ValueError('Sample above full scale')


def room_bands(paths):
    """Figures 2 and 3. Use the same rectangular bands for both sets of responses."""
    n = 262144
    f = np.fft.rfftfreq(n, 1/FS)
    h = np.fft.rfft(paths, n, axis=0)
    centre = h[:, :2] + h[:, 2:]

    def band(c):
        return (f >= c / 2**(1/6)) & (f < c * 2**(1/6))

    delays = []
    for hz in (100, 125, 160, 200, 250, 315, 400, 500):
        bins = band(hz)
        cross = centre[bins, 0] * centre[bins, 1].conj()
        phase = 2j * np.pi * f[bins] / 1e6
        # Refine the best discrete lag locally. A narrow band can have several maxima.

        def score(us):
            return (cross @ np.exp(phase * us)).real

        step = 1e6 / FS
        lag = max(np.arange(-48, 49) * step, key=score)
        fit = minimize_scalar(lambda t: -score(t), method='bounded',
                              bounds=(max(-1000, lag-step), min(1000, lag+step)))
        delays.append(abs(fit.x))
    print('Fig 2 |lag| in µs', np.round(delays, 3), 'max ms', max(delays)/1000)
    errors, pans = [], []
    for hz in (1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500):
        bins = band(hz)
        ll, lr, rl, rr = np.sum(abs(h[bins])**2, axis=0)
        left, right = np.sum(abs(centre[bins])**2, axis=0)
        pans.append(10*np.log10([ll/lr, rr/rl]))
        errors.append(10*np.log10([left/right, (ll/lr)/(rr/rl), (ll+lr)/(rr+rl)]))
    print('Fig 3 |D_b| in dB', abs(np.array(errors)[:, 1]).round(3))
    print('RMS dB (centre, mirrored ILD, total energy)', np.sqrt(np.mean(np.square(errors), axis=0)))
    print('Near minus far in dB (left pan, right pan) by band', np.round(pans, 4))
    print('Mean ILD by pan in dB', np.mean(pans, axis=0), 'minimum', np.min(pans))
    energy = np.sum(abs(centre)**2, axis=1)
    base = energy[(f >= 250) & (f < 2000)].mean()
    levels = [10*np.log10(energy[band(hz)].mean()/base)
              for hz in (2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500)]
    print('Centre from 2 to 12.5 kHz in dB', np.round(levels, 3), 'RMS', np.sqrt(np.mean(np.square(levels))))
    print('LL at frame 20', paths[20, 0])


def figures():
    # Measure the digital shelf from an antisymmetric impulse (side = 1).
    x = np.zeros((FS, 2))
    x[0] = [1, -1]
    freqs = np.unique(np.rint(np.geomspace(20, 20000, 90)).astype(int))
    print('Fig 4 frequency in Hz', freqs)
    for width in (110, 120, 150):
        side = ref.smart_width(x, FS, width)[:, 0]
        gain = 20*np.log10(abs(np.fft.rfft(side)))
        print(width, 'gain in dB', gain[freqs].round(4), 'at 60 Hz and 1 kHz', gain[[60, 1000]])
    x[0] = .5
    for most in (.2, .4):
        lift = ref.attack_lift(x[:2401], FS, most)[:, 0]
        print('Fig 5', 'Low' if most == .2 else 'High', '0 to 50 ms in 0.25 ms steps, dB',
              (20*np.log10(1+lift[::12])).round(4))


def iacc(y):
    values = []
    for hz in (500, 1000, 2000):
        sos = signal.butter(3, [hz / np.sqrt(2), hz * np.sqrt(2)], 'bandpass', fs=FS, output='sos')
        a, b = signal.sosfiltfilt(sos, y, axis=0).T
        n = 1 << (2 * len(a)).bit_length()
        corr = np.fft.irfft(np.fft.rfft(a, n) * np.fft.rfft(b, n).conj(), n)
        values.append(np.max(abs(corr[np.arange(-48, 49)])) / np.sqrt((a @ a) * (b @ b)))
    return np.mean(values)


def width_table(original, paths, demo):
    n = 20 * FS
    f = np.fft.rfftfreq(n, 1/FS)
    z = np.fft.rfft(np.random.default_rng(3).standard_normal(n))
    z[1:] /= np.sqrt(f[1:])
    z[(f < 60) | (f > 16000)] = 0
    mono = np.fft.irfft(z, n)
    noise = np.repeat((.05 * mono / mono.std())[:, None], 2, axis=1)
    for name, x in [('mono noise', noise), ('demo', song(demo, FS).astype(float))]:
        if len(x) != n:
            raise ValueError('Expected 20 seconds at 48 kHz')
        for width in (0, 100, 110, 120):
            wide = ref.smart_width(x, FS, width) if width > 100 else x
            y = ref.room(wide, FS, paths if width else original)
            print(name, width or 'original', 'IACC', iacc(y))


def high_rates(run):
    """Compare C outputs on periodic, equal-amplitude tones with matched phases."""
    hz = np.arange(1, 20001)
    tones = np.exp(2j*np.pi*np.random.default_rng(4).random(len(hz)))

    def spectrum(rate, ch):
        bins = np.zeros(rate//2+1, complex)
        bins[hz] = tones * rate * .05 / np.sqrt(2 * len(hz))
        x = np.zeros((2*rate, 2))
        x[:, ch] = np.tile(np.fft.irfft(bins), 2)
        y = run(x, rate, mode=4)[rate:]
        return np.fft.rfft(y, axis=0)[hz] / rate

    for base, taps in [(44100, (191, 35, 19)), (48000, (111, 35, 19))]:
        reference = np.stack([spectrum(base, ch) for ch in (0, 1)])
        delay = 0
        for factor, length in zip((2, 4, 8), taps):
            rate = base * factor
            delay = 2 * delay + length + 1
            out = np.stack([spectrum(rate, ch) for ch in (0, 1)])
            delta = out * np.exp(2j*np.pi*hz*delay/rate)[:, None] - reference
            db = 10*np.log10(np.sum(abs(delta)**2) / np.sum(abs(reference)**2))
            print(rate, 'extra delay ms', delay * 1000/rate, 'relative RMS error dB', db)


def shared_lift(run):
    """Six 300 ms bursts. The measurement window starts at each input onset."""
    rng = np.random.default_rng(5)
    segment = int(.3 * FS)
    y = rng.standard_normal((6, segment, 2))
    sos = signal.butter(4, [3000, 14000], 'bandpass', fs=FS, output='sos')
    y = signal.sosfilt(sos, y, axis=1)
    y *= np.exp(-np.arange(segment) / (.03 * FS))[None, :, None]
    y *= .55 / np.max(abs(y), axis=1, keepdims=True)
    stereo = y.reshape(-1, 2)
    mono = np.repeat(stereo[:, 1:], 2, axis=1)
    right = stereo * [0, 1]
    for name, x in [('centre', mono), ('right', right), ('independent', stereo)]:
        energies = []
        for p, d in [(100, 0), (120, 0), (100, 1), (120, 1)]:
            out = run(x, width=p, dynamics=d, mode=4)
            section = out.reshape(6, segment, 2)[:, :FS//100]
            energies.append(np.sum(section**2))
        print(name, 'lift (width, dynamics, both) dB', 10*np.log10(np.array(energies[1:])/energies[0]))


def engine_tests(run):
    for width in (100, 120):
        y = run([[.5, .1]], width=width, dynamics=2)
        print('Stereo example', width, 'mid', y.mean(), 'dB vs .42', 20*np.log10(y.mean()/.42))
    count = 0
    for rate in (44100, FS):
        x = np.repeat(np.random.default_rng(6).uniform(-.5, .5, (rate, 1)), 2, axis=1)
        for dyn, mode in product(range(3), range(5)):
            base = run(x, rate, dynamics=dyn, mode=mode)
            for width in (105, 120, 150):
                wide = run(x, rate, width, dynamics=dyn, mode=mode)
                if base.tobytes() != wide.tobytes():
                    raise ValueError((rate, width, dyn, mode))
                count += 1
    print('Bit-identical dual-mono comparisons', count)
    t = np.arange(2*FS)/FS
    for hz in ([60], [1000], [261.63, 329.63, 392]):
        wave = sum(np.sin(2*np.pi*h*t) for h in hz) * (.5/len(hz))
        x = np.repeat(wave[:, None], 2, axis=1).astype('f')
        y = run(x, dynamics=2)[FS:]
        dry = x[FS:].astype(float)
        print(hz, 'bit-identical', y.tobytes() == dry.tobytes(),
              'RMS gain dB', 10*np.log10(np.sum(y**2) / np.sum(dry**2)))
    x = np.random.default_rng(7).uniform(-1, 1, (FS, 2))

    def split(n):
        return run(x, width=150, dynamics=2, mode=4, block=n)

    base = split(FS)
    for n in (1, 137, 1024, 2048, 4095):
        print('Frames', n, 'max abs error vs 48000', np.max(abs(split(n) - base)))


def dither(lib):
    convert = C.CDLL(str(lib)).convert
    convert.argtypes = [np.ctypeslib.ndpointer(np.float32, ndim=1), C.c_int]
    convert.restype = None
    x = np.random.default_rng(8).uniform(-.9, .9, 2**20).astype('f')
    y = x.copy()
    convert(y, len(y))
    rms = np.sqrt(np.mean((y.astype(float) - x*32768)**2))
    print('Dither RMS in LSB, dB vs peak and sine RMS', rms, 20*np.log10(rms/32768),
          20*np.log10(rms*np.sqrt(2)/32768))
    steps = np.arange(-32768, 32768, dtype='f')
    exact = steps / 32768
    convert(exact, len(exact))
    if not np.array_equal(steps, exact):
        raise ValueError('16-bit bypass')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--demo', type=Path, help='local side-street.flac (default: Git history)')
    parser.add_argument('--original', type=Path, help='original 48 kHz response (default: Git history)')
    parser.add_argument('--jobs', type=int, default=1, help='workers for the C/Python comparison')
    parser.add_argument('--quick', action='store_true', help='skip the 768 C/Python comparisons')
    args = parser.parse_args()
    print(platform.machine(), platform.python_version(), np.__version__, scipy.__version__)
    for cmd in (['cc', '--version'], ['ffmpeg', '-version']):
        print(subprocess.check_output(cmd, text=True).splitlines()[0])
    for rate, expected in WAV_HASHES.items():
        wav = ROOM / f'surround-{rate}.wav'
        if hashlib.sha256(wav.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Unexpected response file: {wav}')
        print(wav.name, expected)
    original = local_file(args.original, ORIGINAL, 'cb57697955cac8a854fb1b86795c006214a5be08773fe28323a98179761bf558')
    original = np.frombuffer(original, '<f4', offset=56).reshape(-1, 4).astype(float)
    demo = local_file(args.demo, DEMO, '6f9f926c846dc82738efbf6bfe4617e514d493ea2bf6a8d7c52a634f2b670902')
    paths = ref.load_paths(FS)
    for label, response in [('Original', original), ('DSE', paths)]:
        print(label, '48 kHz')
        room_bands(response)
    figures()
    width_table(original, paths, demo)
    with tempfile.TemporaryDirectory() as tmp:
        lib = compile_player(Path(tmp))
        print('Base-rate room allocation (host bytes)', C.CDLL(str(lib)).room_bytes())
        run = player(lib)
        shared_lift(run)
        engine_tests(run)
        high_rates(run)
        dither(lib)
        if not args.quick:
            matrix(lib, demo, args.jobs)


if __name__ == '__main__':
    main()
