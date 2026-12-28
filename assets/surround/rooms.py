"""Generate the DSE Pro listening room offline. See room-notice.txt for inputs."""
from hashlib import sha256
from pathlib import Path
import struct
import sys

import h5py
import numpy as np
from scipy import signal
from scipy.fft import irfft, rfft, rfftfreq
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import minimize
from scipy.sparse import csr_matrix
from scipy.special import expit

from mirror import DIRECT, fade, ms, time_ms, window


HERE = Path(__file__).parent
CLASSIC = {
    44100: 'f4edf26a5fb2a5ebe5d26da3df3e0bad648f28ebe8a584fd9224d18cfe21cf05',
    48000: '88d15c2513e0dd3e899928e9b0b34b0e7a2a0197bf1d77cc0a2658af5b68b2c9',
}
KEMAR = '2768ac841213a7ae11d1ea7fd0f25a69b39216102dc5dd913ea6ba0f0dc57e28'
ROOM_BAND = (300, 750, 13200, 17500)

# Each entry launches a pair of reflection clusters. Time after the direct
# sound (ms), azimuth (+ towards the source side), elevation, pressure,
# separation in time between the two speakers (ms), scattering span (ms).
CLUSTERS = [
    (10.3,   75,   0, 1.00, 1.7, 1.5), (12.6,   32,  50, .93, 1.4, 1.3),
    (15.3,  -65,  10,  .92, 1.5, 1.5), (17.0,   96,  30, .72, 1.2, 2.5),
    (19.1,   45,  70, 1.00, 1.8, 2.3), (21.2,  -84, -30, .63, 1.6, 2.9),
    (23.4,  105, -10,  .84, 1.8, 3.0), (25.7,  -64,  50, .70, 1.7, 3.0),
    (27.5,  126,  30,  .73, 1.5, 3.2), (29.6,  -90,   0, .80, 2.0, 3.1),
    (32.4,   90,  80,  .78, 2.1, 3.4), (34.8,  150, -20, .69, 2.0, 3.9),
    (37.8, -120,  20,  .75, 1.8, 4.0), (39.9,  120,  60, .67, 2.4, 4.4),
    (42.8,   85,  10,  .64, 2.1, 4.6), (45.0, -150,  30, .65, 2.3, 4.6),
    (48.8,   80, -20,  .63, 2.7, 5.4), (51.7,  -96,  50, .59, 2.8, 5.4),
    (54.4,  145,  10,  .52, 2.4, 6.0), (57.4,  -90, -10, .49, 2.7, 6.6),
    (60.8,  100,  60,  .45, 3.0, 6.8), (64.0, -108,  30, .41, 3.2, 7.3),
]
# Elevation and positive azimuths, with a second set mirrored to the right.
DIFFUSE = [
    (-30, [54, 84, 114, 144]), (-10, [40, 75, 100, 120, 145, 165]),
    (10, [25, 60, 85, 110, 130, 155, 175]), (30, [48, 78, 96, 120, 150]),
    (50, [24, 72, 104, 144]), (70, [60, 120, 165]),
]


def checked(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'Unexpected measurement: {path}')
    return data


def gain(db):
    return 10**(db/20)


def mid_side(x):
    """Change the speaker basis while leaving the two ears separate. Self-inverse."""
    return np.column_stack((x[:, :2] + x[:, 2:], x[:, :2] - x[:, 2:])) * np.sqrt(.5)


def directions(path):
    checked(path, KEMAR)
    with h5py.File(path) as f:
        angles = f['SourcePosition'][:, :2]
        h = f['Data.IR'][:].transpose(0, 2, 1)

    # One minimum-phase inverse for all angles and both ears. Weight each
    # elevation ring by the solid angle it covers, over the measured region.
    el, count = np.unique(angles[:, 1], return_counts=True)
    area = np.diff(np.sin(np.deg2rad(np.r_[el - 5, 90]))) / count
    weights = area[np.searchsorted(el, angles[:, 1])]
    h *= (1 - fade(np.arange(512), 150, 230))[None, :, None]
    spectrum = rfft(h, 1024, axis=1)
    power = np.average(np.mean(abs(spectrum)**2, axis=2), weights=weights, axis=0)
    # A diffuse field illuminates the head from all measured directions.
    # Mirroring each direction swaps ears, hence equal power and real cross-power.
    left, right = spectrum.transpose(2, 0, 1)
    cross = np.average((left.conj()*right).real, weights=weights, axis=0)
    cep = irfft(-.5 * np.log(np.maximum(gaussian_filter1d(power, 2), .025)))
    cep[1:512] *= 2
    cep[513:] = 0
    taps = irfft(spectrum * np.exp(rfft(cep))[None, :, None], axis=1)[:, :320]
    taps *= (1 - fade(np.arange(320), 240, 319))[None, :, None]
    head = {(round(az, 5), elevation): pair for (az, elevation), pair in zip(angles, taps)}
    return head, cross / power


def early(head, n):
    rng = np.random.default_rng(273)
    out = np.zeros((n, 4))
    for i, (ms, az, el, pressure, offset, span) in enumerate(CLUSTERS):
        for speaker, side in enumerate((1, -1)):
            pair = head[side * az % 360, el]
            count = 19 if i < 6 else 47
            power = rng.exponential(size=count)
            power[0] = 0
            amplitude = rng.choice([-1, 1], count) * np.sqrt(power * .53 / power.sum())
            amplitude[0] = np.sqrt(.47)
            level = pressure * (1.7 if el >= 40 else 1.)
            start = ms + (-1)**i * side * offset / 2
            delays = start + span * np.sort(rng.random(count)**1.5)
            delays[0] = start
            # Remove one common flight time, keeping both ears' relative timing.
            taps = np.rint(delays * 44.1).astype(int) + DIRECT[44100] - 50
            for k, weight in zip(taps, amplitude):
                out[k:k + len(pair), 2*speaker:2*speaker+2] += level * weight * pair
    return out


def diffuse(head, t):
    rng = np.random.default_rng(1060)
    n = len(t)
    out = np.zeros((n, 4))
    for el, angles in DIFFUSE:
        for az in angles:
            for side in (1, -1):
                pair = head[side * az % 360, el]
                # Independent scattered paths for each speaker. A single ray
                # reaches both ears through its measured pair of responses.
                delays = np.arange(n//25)[:, None]*25 + rng.integers(25, size=(n//25, 2))
                rays = np.zeros((n, 2))
                rays[delays, np.arange(2)] = rng.choice([-1, 1], delays.shape)
                y = signal.fftconvolve(rays[:, :, None], pair[:, None, :], axes=0)
                out += (1. if 55 <= az <= 145 else .72) * y[:n].reshape(n, 4)

    def low(hz):
        sos = signal.butter(2, hz, fs=44100, output='sos')
        return signal.sosfiltfilt(sos, out, axis=0)

    # The upper bands die away first. Smoothly end inside the original FIR.
    bass, body = low(1800), low(5800)
    bands = [(bass, 1.10), (body - bass, .94), (out - body, .76)]
    tail = sum(x * gain(-60 * t[:, None] / (.84 * relative)) for x, relative in bands)
    return tail * window(t, .018, .046, .55, .672)[:, None]


def match(h, reference):
    """Scale one pair of returns to the energy of the displaced reflections."""
    f = rfftfreq(65536, 1/44100)
    hz = 125 * 2**(np.arange(-4, 60)/8.)
    bins = np.searchsorted(f, hz * 2**(1/16))

    def smooth(spectrum):
        p = np.sum(abs(spectrum)**2, axis=1)
        bands = [np.mean(p[a:b]) for a, b in zip(bins, bins[1:])]
        return gaussian_filter1d(bands, 3.4)

    y = rfft(h, 65536, axis=0)
    ratio = np.sqrt(smooth(rfft(reference, 65536, axis=0)) / smooth(y))
    eq = np.interp(np.log(f + 1), np.log(hz[1:] + 1), ratio)
    return irfft(y * eq[:, None], axis=0)[:len(h)]


def bandpass(f, low, high):
    """Zero-phase response of the two passes used to measure the room."""
    sos = signal.butter(3, (low, high), 'bandpass', fs=44100, output='sos')
    return abs(signal.freqz_sos(sos, worN=f, fs=44100)[1])**2


def reflection_loss(h, t, n, f, hz, bands, *, pan=.76):
    """Fit the first 80 ms for the centre, stereo difference and each speaker."""
    low = (f >= 220) & (f <= 3100)
    voice = bandpass(f[low], 500, 1500)[None, :]**2
    lag = np.exp(2j*np.pi*f[low, None]*np.array([0, 0, 12, -12])/44100)
    early = rfft(mid_side(h) * (1-fade(t, 78, 83))[:, None], n, axis=0)
    mirror = 520 * window(hz, 400, 750, 13000, 15600)**2 / len(hz)

    def pairs(paths):
        return np.column_stack((paths, mid_side(paths)))

    def correlation(y, weight, phase, target=None, strength=None):
        left, right = y[:, ::2], y[:, 1::2]
        p, q = (weight @ abs(ear)**2 for ear in (left, right))
        norm = np.sqrt(p*q)
        rho = (weight @ (left.conj()*right*phase).real) / norm
        if target is None:
            return rho
        error = rho - target
        residual = error * strength
        cross = .5 * (weight.T @ (residual/norm))
        grad = np.empty_like(y)
        grad[:, ::2] = cross*right*phase - .5*left*(weight.T @ (residual*rho/p))
        grad[:, 1::2] = cross*left*phase.conj() - .5*right*(weight.T @ (residual*rho/q))
        return np.sum(error*residual), grad[:, :4] + mid_side(grad[:, 4:])

    # Above the voice band a fixed delay cannot align the fine structure
    # of the two ears. Use each direct path's own phase as the reference.
    high = (f >= 900) & (f <= 16000)
    filters = np.array([bandpass(f[high], a, b)**2 for a, b in
                        [(1500, 3500), (3500, 8000), (8000, 13000)]])
    dry = pairs(rfft(mid_side(h)*(1-fade(t, 1.8, 2.2))[:, None], n, axis=0)[high])
    phase = np.exp(1j*np.angle(dry[:, ::2]*dry[:, 1::2].conj()))
    target = correlation(dry, filters, phase) * [.94, .94, .82, .82]

    def loss(x, delta, dx):
        # Use zero lag for centre and stereo difference, ±12 frames for hard pans.
        a, grad = correlation(pairs(early[low]+delta[low]), voice, lag,
                              [.93, -.91, pan, pan-.005], [1800, 1260, 1800, 1800])
        dx[low] += grad
        b, grad = correlation(pairs(early[high]+delta[high]), filters, phase,
                              target, np.array([20, 20, 12])[:, None])
        dx[high] += grad

        # Match LL to RR and LR to RL in each band, retaining pan contrast.
        speakers = mid_side(x)
        power = bands @ abs(speakers)**2
        diff = np.log(power[:, :2] / power[:, 3:1:-1])
        penalty = diff * mirror[:, None]
        slope = np.column_stack((penalty, -penalty[:, ::-1]))
        dx += mid_side((bands.T @ (slope / power)) * speakers)
        return a + b + np.sum(diff * penalty)

    return loss


def energy_loss(h, t, count):
    """Fit the Calypso reflection levels relative to this room's own direct sound."""
    n = 4096
    f = rfftfreq(n, 1/44100)
    voice = bandpass(f, 480, 3250)[:, None]
    bright = bandpass(f, 1000, 8000)[:, None]
    t = t[:n]
    early = np.searchsorted(t, 2)
    base = mid_side(h[:n]) * (1-fade(t, 63, 90))[:, None]
    windows = np.column_stack([window(t, a-.2, a+.2, b-.2, b+.2)
                               for a, b in [(2, 7), (7, 15), (15, 45)]])

    def energy(y):
        return y[:, ::2]**2 + y[:, 1::2]**2

    # Rows are 2–7, 7–15 and 15–45 ms. Columns are centre and difference.
    spectrum = rfft(base, axis=0)
    direct = energy(irfft(spectrum * voice, axis=0))[:early].sum(axis=0)
    target = direct * 10**(np.array([[-11.7, -8.8], [-14.3, -17.3], [-16.4, -18.6]]) / 10)
    # Limit individual reflections at each speaker as well as total energy.
    bound = 10**(-18/10) * energy(mid_side(irfft(spectrum * bright, axis=0)))[:early].max(axis=0)

    def loss(change, taps):
        data = base.copy()
        data[:count] += change
        z = rfft(data, axis=0)
        y = irfft(z * voice, axis=0)
        diff = (windows.T @ energy(y)) / target - 1
        residual = diff * [[5.5, 4.5], [.6, .06], [2, 1.3]]
        grad = 2*y * np.repeat(windows @ (residual/target), 2, axis=1)
        back = rfft(grad, axis=0) * voice

        y = mid_side(irfft(z * bright, axis=0))
        over = np.maximum(energy(y)/bound - 1, 0)
        over[:early] = 0
        grad = 2*y * np.repeat(.015*over/bound, 2, axis=1)
        back += rfft(mid_side(grad), axis=0) * bright
        taps += irfft(back, axis=0)[:count]
        return np.sum(diff*residual) + .015*np.sum(over**2)

    return loss


def bass_projection(envelope, corner=250):
    """Remove bass inside the fit so the tone and spatial terms see the same correction."""
    use = envelope[:, 0] > 0
    n = use.sum()
    width = corner*n/44100
    bass = signal.windows.dpss(n, width, int(np.ceil(2*width))+8)
    tapered = np.zeros((len(bass), len(envelope)))
    tapered[:, use] = bass * envelope[use].T
    # Factor once. The correction and its gradient use the same symmetric map.
    return np.linalg.solve(np.linalg.cholesky(tapered[:, use] @ bass.T), tapered)


def auditory_bands(f, width):
    def erb(x):
        return 21.4 * np.log10(1 + .00437*x)

    grid = np.arange(erb(280), erb(17500), .36)
    hz = (10**(grid/21.4) - 1) / .00437
    bands = np.exp(-.5*((erb(f) - grid[:, None]) / width)**2)
    bands /= bands.sum(axis=1, keepdims=True)
    bands[bands < 1e-9] = 0
    return hz, csr_matrix(bands)


def fit(reference, change, mask, t, *, flatten=False):
    """Constrain tone, left-right balance and pan contrast in overlapping auditory bands."""
    n = 32768
    f = rfftfreq(n, 1/44100)
    hz, bands = auditory_bands(f, .30 if flatten else .38)

    def features(x):
        # a,b are the ears for mid input and c,d for side input. The cross
        # terms give the difference between speakers, pan contrast and the
        # imaginary part of the interaural cross-spectrum of a centred sound.
        a, b, c, d = x.T
        aa, bb, cc, dd = (abs(x)**2).T
        ac, bd = 2*(a.conj()*c).real, 2*(b.conj()*d).real
        return np.column_stack((aa+bb, cc+dd, aa-bb, cc-dd, ac+bd, ac-bd, 2*(a.conj()*b).imag))

    original = features(rfft(mid_side(reference), n, axis=0))
    target = bands @ original
    p, q = target[:, 0].copy(), target[:, 1].copy()
    total = p + q
    contrast = target[:, 5] / total
    phase = .65*(1-fade(hz, 1150, 2300))/p
    if flatten:
        # Keep the broad tone close to bypass. Headphone compensation is
        # separate from the spatial response.
        use = (hz >= 500) & (hz < 14000)
        strength = .86 + .14*fade(hz, 450, 1100)
        for i, amount in [(0, 1), (1, .92)]:
            db = 10*np.log10(target[:, i])
            target[:, i] *= gain(2*amount*strength * (db[use].mean() - db))
        # Aim for 0.08 dB of roll-off. Power targets take twice the dB offset in gain().
        target[:, 0] *= gain(-.16*fade(hz, 2350, 3700))
        # Near vs far ear, averaged over the two speakers, is about
        # 10 dB in the measured treble. Retain some local variation.
        near = np.tanh(np.log(10)*8.95/20)
        contrast += .8 * window(hz, 2450, 4300, 11800, 14600) * (near-contrast)
        # Allow for the high shelf at 115% width on the difference.
        target[:, 1] *= gain(-1.6*fade(hz, 650, 1700))
        target[:, 6] = 0
        weights = np.column_stack([33/p, 13.5/q, 25/p, 10/q, 6.2/total,
                                   3.08/total/(1 - .92*contrast**2), 12*(1-fade(hz, 1150, 2300))/p])
        limits = (320, 470, 12200, 14900)
        spatial = reflection_loss(reference + change, t, n, f, hz, bands)
    else:
        target[:, 0] *= gain(2 * .05 * window(hz, 380, 900, 1900, 4000))
        target[:, 1] *= gain(2 * .24)
        target[:, 6] = 0
        weights = np.column_stack([2.1/p, 1.6/q, 1.75/p, .8/q, 1.35/total,
                                   .99/total/(1 - .76*contrast**2), phase])
        limits = (290, 460, 13700, 16500)
    target[:, 2:5] = 0
    target[:, 5] = contrast * (target[:, 0] + target[:, 1])
    weights = (weights * window(hz, *limits)[:, None])**2 / len(hz)

    # Also discourage new narrow peaks within a band.
    smooth = np.column_stack([np.interp(f, hz, r) for r in (p, q)])
    density = mask[::2] / (f + 230)
    local = (.26/smooth)**2 * density[:, None] / density.sum()
    # Protect sustained notes against changes inside a band. Soften the
    # weighting of deep nulls and ease off above the vocal range.
    point = original[:, :2]
    curve = mask[::2] * (1 - fade(f, 3250, 6750) + .03) / (f + 230)
    detail = ((.09 if flatten else .175) / (.7*smooth + .3*point))**2 * (curve / curve.sum())[:, None]
    penalty = (.024 if flatten else .08) / np.sum(reference**2)
    base = rfft(mid_side(reference + change), n, axis=0)
    times = (2, 4, 15, 36) if flatten else (7, 14, 55, 115)
    count = np.searchsorted(t, times[-1])
    envelope = window(t[:count], *times)[:, None]
    scale = mask[::8] * np.sqrt((rfftfreq(8192, 1/44100) + 300)/5400)

    if flatten:
        projection = bass_projection(envelope)
        energy = energy_loss(reference + change, t, count)

    def gate(x):
        return envelope*x - projection.T @ (projection @ x)

    def filtered(z):
        return irfft(rfft(z, 8192, axis=0) * scale[:, None], axis=0)[:count]

    def residual(z):
        # Keep the correction out of the direct sound, even after filtering.
        if flatten:
            return gate(filtered(z.reshape(count, 4)))
        return filtered(z.reshape(count, 4) * envelope)

    def loss(z):
        taps = residual(z)
        delta = rfft(taps, n, axis=0)
        x = base + delta
        power = features(x)
        diff = bands @ power - target
        peak = np.maximum(power[:, :2] - 1.85*smooth, 0)
        value = np.sum(weights * diff**2) + penalty * (z @ z) + np.sum(local * peak**2)
        shift = power[:, :2] - point
        value += np.sum(detail * shift**2)
        # Back-propagate through the band sums and the four spectra.
        grad = bands.T @ (weights * diff)
        grad[:, :2] += local * peak
        grad[:, :2] += detail * shift
        m, s, u, v, w, k, j = grad.T
        a, b, c, d = x.T
        dx = np.column_stack(((m+u)*a + (w+k)*c - 1j*j*b, (m-u)*b + (w-k)*d + 1j*j*a,
                              (s+v)*c + (w+k)*a, (s-v)*d + (w-k)*b))
        if flatten:
            value += spatial(x, delta, dx)
        grad = irfft(dx, axis=0)[:count] * n
        if flatten:
            value += energy(taps, grad)
            back = filtered(gate(grad))
        else:
            back = envelope * filtered(grad)
        return .5*value, back.ravel() + penalty*z

    result = minimize(loss, np.zeros(count*4), jac=True, method='L-BFGS-B',
                      options={'ftol': 1e-7 if flatten else 1e-12, 'gtol': 5e-7,
                               'maxiter': 6400 if flatten else 1400, 'maxcor': 8})
    if not result.success:
        raise RuntimeError(result.message)
    correction = mid_side(residual(result.x))
    if not flatten:
        correction *= window(t[:count], 2, 5, 103, 115)[:, None]
    return correction


def reflections(reference, head):
    t = (np.arange(len(reference)) - DIRECT[44100]) / 44.1
    old = reference * fade(t, 7, 12)[:, None]
    first = mid_side(early(head, len(t)))
    late = mid_side(diffuse(head, t/1000))
    room = mid_side(old)
    # Put more of the stereo difference into the late field than the centre.
    for columns, share, db in [(slice(0, 2), .34, .25), (slice(2, 4), .53, 1.7)]:
        a = match(first[:, columns], room[:, columns])
        b = match(late[:, columns], room[:, columns])
        room[:, columns] = gain(db) * (np.sqrt(1-share)*a + np.sqrt(share)*b)

    # Power-complementary crossover. Retain the original bass and extreme top.
    scene = mid_side(room) * fade(t, 6.5, 9)[:, None]
    mask = window(rfftfreq(65536, 1/44100), *ROOM_BAND)
    angle = np.pi * .5 * mask[:, None]
    delta = rfft(scene, 65536, axis=0)*np.sin(angle) - rfft(old, 65536, axis=0)*(1-np.cos(angle))
    change = irfft(delta, axis=0)[:len(t)] * window(t, 2, 5, 658, 678)[:, None]
    correction = fit(reference, change, mask, t)
    change[:len(correction)] += correction
    return change


def protect_bass(change, rate, start):
    """Alternate bass removal and time gating to keep the direct taps intact."""
    cut = 1 - fade(rfftfreq(65536, 1/rate), 285, 365)
    gate = window(time_ms(change, rate), start, start+3, 635, 678)[:, None]
    for _ in range(12):
        low = rfft(change, 65536, axis=0) * cut[:, None]
        change -= gate * irfft(low, axis=0)[:len(change)]


def decay_time(t):
    """Ramp in the decay after 6 ms. Return elapsed seconds and a separate onset weight."""
    t = np.maximum(t-6, 0)
    return (t + 4*np.expm1(-t/4))/1000, 1 - np.exp(-(t/18)**2)


def balance(rooms, classic):
    """Shorten the existing reflections, then refit their tone and direction."""
    reference = rooms[44100] * gain(-.76)
    for rate, h in rooms.items():
        # Smoothly increase the loss per second towards the treble.
        elapsed, onset = decay_time(time_ms(h, rate))
        f = rfftfreq(65536, 1/rate)
        spectrum = rfft(h, 65536, axis=0)
        edges = [fade(f, a, b) for a, b in [(275, 400), (540, 1000), (1350, 3000), (3800, 8300)]]
        for i, (slope, depth) in enumerate([(195, 4), (265, 6.5), (315, 4), (360, 3)]):
            band = edges[i] - edges[i+1] if i+1 < len(edges) else edges[i]
            taps = irfft(spectrum * band[:, None], axis=0)[:len(h)]
            h += taps * (gain(-slope*elapsed - depth*onset)-1)[:, None]
        delta = h - classic[rate]
        protect_bass(delta, rate, 2)
        h[:] = classic[rate] + delta

    mask = window(rfftfreq(65536, 1/44100), 270, 475, 13200, 16500)
    change = fit(reference, rooms[44100]-reference, mask, time_ms(reference, 44100), flatten=True)
    apply_reflections(rooms, change, 36)


def apply_reflections(rooms, change, stop):
    """Use the same fit at both rates. Gate again after resampling."""
    for rate, h in rooms.items():
        delta = change
        if rate == 48000:
            delta = signal.resample_poly(change, 160, 147, axis=0, window=('kaiser', 12.0))
        section = slice(*np.searchsorted(time_ms(h, rate), [2, stop]))
        h[section] += delta[section]


def bass_decay(h, basis):
    """Fit the shape and slope of the low octave decays, summed over all four paths."""
    # Decimate the band-limited analysis by 16. Leave the playback taps at 44.1 kHz.
    n = 32768
    f = rfftfreq(n, 1/44100)[:1025]
    t = (16*np.arange(2048)-DIRECT[44100]) / 44.1
    bands = [63, 100, 125, 200, 250, 315, 400, 500]
    filters = np.array([bandpass(f, hz/np.sqrt(2), hz*np.sqrt(2)) for hz in bands])
    filters[:, -1] = 0
    base = rfft(ms(h), n, axis=0)[:len(f)]
    change = rfft(basis, n, axis=0)[:len(f)]
    # Avoid counting pre-arrival filter ringing at the wrapped end.
    gate = np.clip(.5 + t*44.1/16, 0, 1) * (1-fade(t, 550, 635))
    # Calypso times (ms) to fall by 5, 10, 15, 20 and 25 dB in each band.
    times = np.array([[20.6, 38.2, 60.2, 78.9, 125.6], [18.3, 38.8, 64.3, 77.3, 116.8],
                      [19.3, 33.6, 59.7, 72.2, 101.8], [3.8, 22.4, 40.4, 56.7, 69.6],
                      [3.2, 17.8, 38.5, 51.7, 62.5], [3.9, 8.1, 33., 46.8, 60.9],
                      [5.7, 16.9, 33.8, 44.9, 60.9], [5.7, 16.8, 29.8, 40.2, 56.1]])
    pick = np.arange(len(bands))[:, None], np.rint((times*44.1+DIRECT[44100])/16).astype(int)
    target = -6*np.log(10) / np.array([347, 303, 243, 202, 211, 202, 171, 149])
    level = -np.log(10)*np.arange(1, 6)/2
    weight = .004 * np.array([1, .8, .8, .7, .6])

    def loss(z):
        y = irfft((base + change@z)[None, :, :] * filters[:, :, None], axis=1)
        power = np.sum(y*y, axis=2)*gate
        energy = np.cumsum(power[:, ::-1], axis=1)[:, ::-1][:, :650]
        decay = np.log(energy / energy[:, :1])
        # A soft -5 to -25 dB window keeps the regression differentiable.
        start = expit((level[0]-decay)/.18)
        end = expit((decay-level[-1])/.18)
        w = start*end
        dt = t[:650] - (w@t[:650]/w.sum(axis=1))[:, None]
        dy = decay - (w*decay).sum(axis=1, keepdims=True)/w.sum(axis=1, keepdims=True)
        den = (w*dt**2).sum(axis=1)
        slope = (w*dt*dy).sum(axis=1) / den
        error = slope/target - 1
        # Include the movement of both ends of the fitting window.
        grad = w*dt * (1 + (dy-slope[:, None]*dt)*(start-end)/.18)
        grad *= (1.5*error/(target*den))[:, None]
        diff = decay[pick] - level
        grad[pick] += weight*diff
        grad[:, 0] -= grad.sum(axis=1)
        back = np.zeros_like(power)
        back[:, :650] = grad/energy
        back = 2*y * (np.cumsum(back, axis=1)*gate)[:, :, None]
        adj = (rfft(back, axis=1)*filters[:, :, None]).sum(axis=0) / 1024
        adj[0] *= .5
        value = 1.5*(error@error) + np.sum(weight*diff**2)
        return value, (change.conj().T@adj).real

    return loss


def bass_fit(h):
    """Correct broad bass modes without changing the direct sound or collapsing pans."""
    n = 16384
    t = time_ms(h, 44100)
    count = np.searchsorted(t, 80)
    # Windowed cosines keep the fit smooth in time. Penalize spill past the crossover.
    basis = np.cos(np.arange(count)[:, None]*np.pi/count * np.arange(129)) * np.sqrt(2/count)
    basis[:, 0] /= np.sqrt(2)
    basis *= window(t[:count], 2, 3, 34, 80)[:, None]
    decay = bass_decay(h, basis)
    f = rfftfreq(n, 1/44100)
    band = 1 - fade(f, 370, 568)
    use = band > 0
    f = f[use]
    # Fit in player units, relative to the broad level through the midrange.
    target = gain(-7.85 - .75*fade(f, 365, 510) + .17*(1-fade(f, 95, 385)))
    # A smooth head shadow and short far-ear delay regularize the side
    # response. For mirrored paths, side/mid = (near-far)/(near+far).
    far = gain(-1.1*np.minimum((f/315)**1.3, 2.2))*np.exp(-2j*np.pi*f*.000165)
    ratio = (1-far)/(1+far)
    side = 1/(.2+abs(ratio)**2)
    weight = band[use]/len(f)/target**2
    weight[0] *= .5
    # The measured stereo difference has more energy relative to the centre
    # at 120–250 Hz than in the octaves on either side. Fit that broad shape.
    goal = target*gain(-13 + 9*fade(f, 85, 170) - fade(f, 202, 303))
    # A short delay puts the difference almost in quadrature with the
    # sum. Keep a small in-phase component for the nearer ear. Fitting
    # magnitude alone can put most of the stereo bass in a late echo.
    phase = np.exp(1j*np.deg2rad(70))
    body = 1-fade(f, 330, 440)
    ratio += body * (phase*goal/target - ratio)
    side += 7*body
    spread = 39 * (1-fade(f, 285, 395))
    original = rfft(ms(h[:n]), axis=0)[use]
    spectrum = rfft(basis, n, axis=0)
    reg = .086*np.eye(basis.shape[1])
    reg += 26/len(f) * (spectrum.conj().T @ ((1-band)[:, None]*spectrum)).real
    active = spectrum[use]
    # Condition the overlapping basis before solving for all four paths.
    gram = reg + 4*(active.conj().T @ (weight[:, None]*active)).real
    transform = np.linalg.inv(np.linalg.cholesky(gram).T)

    # Start both components in the first reflection cluster. The optimiser
    # can still move them to match the measured decay and pan cues.
    arrival = np.exp(-2j*np.pi*f*(DIRECT[44100]/44100 + .0043))
    desired = arrival[:, None]*np.column_stack((target, 0*f, 0*f, phase*goal))
    align = (weight * (1-fade(f, 350, 450)))[:, None]
    start = transform.T @ (4*(active.conj().T @ (align*(desired-original))).real)

    # Constrain groups of neighbouring notes as well as individual bins.
    smooth = np.exp(-.5*((f[:, None]-f)/(3 + .032*f[:, None]))**2)
    smooth /= smooth.sum(axis=1, keepdims=True)

    def loss(x):
        z = transform @ x.reshape(-1, 4)
        a, b, c, d = (original + active@z).T
        # MM carries a centred voice. MS and SM leak signal between centre and side.
        level = (abs(a)**2 + abs(b)**2 - target**2)/target
        residual = d - ratio*a
        value, grad = decay(z)
        value += weight @ (9*level**2 + 40*(abs(b)**2 + abs(c)**2) + side*abs(residual)**2)
        difference = (abs(c)**2 + abs(d)**2 - goal**2)/goal
        value += weight @ (spread*difference**2)
        broad = smooth @ level
        error = weight * broad
        value += 55 * (error @ broad)
        slope = (18*level + 110*(smooth.T @ error)/weight)/target
        adj = np.column_stack((slope*a-side*residual*ratio.conj(), (slope+40)*b, 40*c, side*residual))
        adj[:, 2:] += ((2*spread*difference)/goal)[:, None] * np.column_stack((c, d))
        grad += (active.conj().T @ (weight[:, None]*adj)).real
        penalty = reg@z
        return .5*(value+np.sum(penalty*z)), (transform.T @ (grad+penalty)).ravel()

    fit = minimize(loss, start.ravel(), method='L-BFGS-B', jac=True,
                   options={'ftol': 1e-9, 'gtol': 1e-6, 'maxiter': 1800, 'maxcor': 8})
    if not fit.success:
        raise RuntimeError(fit.message)
    return ms(basis @ (transform @ fit.x.reshape(-1, 4)))


def bass(rooms):
    """Shorten the inherited low-frequency tail before fitting the early returns."""
    for rate, h in rooms.items():
        t = time_ms(h, rate)
        elapsed, onset = decay_time(t)
        f = rfftfreq(65536, 1/rate)
        low = 1 - fade(f, 130, 205)
        spectrum = rfft(ms(h), 65536, axis=0) * (1-fade(f, 340, 425))[:, None]
        for band, slope, depth in [(low, 93, 0), (1-low, 135, 4)]:
            taps = irfft(spectrum*band[:, None], axis=0)[:len(h)]
            trim = gain(-slope*elapsed - depth*onset)[:, None] * gain(-np.array([.7, 12, 12, 2.5]))
            h += ms(fade(t, 2, 5)[:, None] * taps * (trim-1))
    correction = bass_fit(rooms[44100]*.5012) / .5012
    apply_reflections(rooms, correction, 80)


def pan_balance(h):
    """Equalise constant-power pans, including sustained notes within each band."""
    n = 8192
    f = rfftfreq(n, 1/44100)
    t = time_ms(h, 44100)
    hz, bands = auditory_bands(f, .32)
    paths = mid_side(h)
    original = rfft(paths, n, axis=0)
    mid, side = np.hsplit(original, 2)
    centre = np.sum(abs(mid)**2, axis=1)
    p, q = bands @ centre, bands @ np.sum(abs(side)**2, axis=1)
    cross = bands @ (2*(mid.conj()*side).real)
    contrast = (cross[:, 0] - cross[:, 1]) / (p + q)

    # The excess starts in the first arrival. Start with a smooth cut
    # on the difference at both ears, including its reflections.
    target = q + window(hz, 490, 835, 12500, 14400) * (p - q)
    curve = np.interp(rfftfreq(65536, 1/44100), hz, np.sqrt(target/q)) - 1
    delta = irfft(rfft(paths[:, 2:], 65536, axis=0) * curve[:, None], axis=0)[:len(h)]
    delta *= fade(t, -.21, 0)[:, None]

    # Refine both components together. Matching the side to the unmodified
    # centre would copy its narrow dip near 1.3 kHz to every pan.
    count = np.searchsorted(t, 31)
    m = window(t[:count], 2, 3.5, 18.6, 31)[:, None]
    s = window(t[:count], -.21, 0, 5, 22)[:, None]
    pm, ps = bass_projection(m, 325), bass_projection(s, 325)

    def gate(z):
        a, b = np.hsplit(z, 2)
        return np.column_stack((m*a - pm.T @ (pm @ a), s*b - ps.T @ (ps @ b)))

    spatial = reflection_loss(h, t, n, f, hz, bands, pan=.785)
    weight = 75 * window(hz, 310, 565, 12500, 14400) / ((p+q)*(1-.94*contrast**2))
    weight = weight**2 / len(hz)
    balance = (120*window(hz, 350, 550, 4200, 4560)/p)**2 / len(hz)
    phase = (50*(1-fade(hz, 1150, 2300))/p)**2 / len(hz)
    # A centred source should have peak interaural correlation at zero
    # lag. Its derivative there weights the imaginary cross-power by Hz.
    align = f * bandpass(f, 500, 1500)**2
    align /= align @ centre

    band = window(f, 510, 820, 1680, 2220) + .64*window(f, 1520, 2260, 3900, 4580)
    fit = band + .25*window(f, 3600, 5200, 12500, 14400)
    treble = window(f, 5500, 7400, 11000, 12500)
    smooth = np.interp(f, hz, p)
    scale = .5*centre + .5*smooth
    tone = (85*fit / scale)**2 / band.sum()
    # Opposite peaks and dips at the ears can cancel in the centre sum.
    # Constrain both the total power and the ear difference in the treble.
    note = (60*(band + .92*treble) / scale)**2 / band.sum()
    ear = (32*treble / scale)**2 / band.sum()
    goal = .5*smooth + .5*gain(-17.2)  # power at -8.6 dB
    outside = (12*(1-window(f, 400, 710, 3900, 4660))**2 + 15*fade(f, 3600, 4400))[:, None]

    # Constrain each reflection group relative to its own direct sound.
    voice = bandpass(f, 480, 3250)[:, None]
    early = fade(t[:n], 1.95, 2.05)[:, None]
    direct = np.sum(irfft(original*voice, axis=0)**2 * (1-early), axis=0)
    power = np.repeat(direct.reshape(2, 2).sum(1), 2)
    first = (early*(1-fade(t[:n], 14, 16)[:, None]) - [.14, .14, .17, .17]*(1-early)) / power
    second = (window(t[:n], 14.8, 15.2, 44, 46)[:, None] - [.014, .014, .012, .012]*(1-early)) / power

    def loss(z):
        taps = np.zeros((n, 4))
        taps[:, 2:] = delta[:n]
        taps[:count] += gate(z.reshape(count, 4))
        change = rfft(taps, axis=0)
        x = original + change
        mid, side = np.hsplit(x, 2)
        # Every equal-power pan has the same total ear power when the
        # two columns have equal power and zero real inner product.
        ears = abs(mid)**2
        cm = np.sum(ears, axis=1)
        cs = np.sum(abs(side)**2, axis=1)
        diff = cs - cm
        pair = 2*(mid.conj()*side).real
        pan = pair.sum(axis=1)
        level = bands @ (pair[:, 0]-pair[:, 1]) - contrast*(bands @ (cm+cs))
        returns = irfft(x*voice, axis=0)
        squared = returns**2
        e = np.sum(squared*first, axis=0).reshape(2, 2).sum(1)
        r = np.sum(squared*second, axis=0).reshape(2, 2).sum(1)
        value = 100000*(r @ r)
        value += np.sum(tone*(diff**2 + pan**2) + note*(cm-goal)**2) + np.sum(weight*level**2)
        # Count both halves of the spectrum except DC and Nyquist.
        spill = outside*abs(change)**2
        value += spill.sum() + spill[1:-1].sum() + 5000*(e @ e) + 50*(z @ z)
        grad = np.zeros_like(x)
        value += 4*spatial(x, change, grad)
        imbalance = ears[:, 0] - ears[:, 1]
        value += ear @ (imbalance**2)
        flat = bands @ cm - p
        bias = bands @ imbalance
        a, b = mid.T
        imag = 2*(a.conj()*b).imag
        offset, lag = bands @ imag, align @ imag
        value += np.sum(balance*flat**2 + balance*bias**2 + phase*offset**2) + 5000*lag**2

        # Propagate the level, phase and timing errors back to the taps.
        common = bands.T @ (contrast*weight*level)
        tilt = bands.T @ (weight*level)
        dy = 4*grad + outside*change
        dy[:, :2] += (ear*imbalance)[:, None]*[1, -1]*mid
        delay = bands.T @ (phase*offset) + 5000*lag*align
        dy[:, :2] += delay[:, None] * np.column_stack((-1j*b, 1j*a))
        cross = (tone*pan)[:, None] + tilt[:, None]*[1, -1]
        dy[:, :2] += (bands.T @ (balance*bias))[:, None]*[1, -1]*mid
        slope = bands.T @ (balance*flat) - tone*diff - common + note*(cm-goal)
        dy[:, :2] += slope[:, None]*mid + cross*side
        dy[:, 2:] += (tone*diff-common)[:, None]*side + cross*mid
        adj = 10000*np.repeat(e, 2)*first + 200000*np.repeat(r, 2)*second
        dy += voice*rfft(returns*adj, axis=0)/n
        return .5*value, gate(irfft(dy, axis=0)[:count]*n).ravel() + 50*z

    result = minimize(loss, np.zeros(4*count), jac=True, method='L-BFGS-B',
                      options={'ftol': 1e-7, 'maxcor': 8})
    if not result.success:
        raise RuntimeError(result.message)
    change = np.zeros_like(h)
    change[:, 2:] = delta
    change[:count] += gate(result.x.reshape(count, 4))
    return mid_side(change)


def voicing(h, rate):
    """Correct the residual tilt in player units, identically at both ears."""
    n = 16384
    f = rfftfreq(n, 1/rate)
    # Average the centre and independent speakers. Smooth across notes
    # and limit the correction to avoid trying to invert a room null.
    a, b, c, d = (abs(rfft(mid_side(h), n, axis=0))**2).T
    power = gaussian_filter1d(.75*(a+b) + .25*(c+d), 22*n/rate)
    correction = 2.5*np.tanh((-8.25 - 10*np.log10(power))/2.5)
    db = -.3*(1-fade(f, 165, 400)) + .3*window(f, 165, 260, 520, 760)
    db -= .5*window(f, 10300, 13200, 14800, 17750)
    db += correction*window(f, 400, 660, 4200, 5250)
    # Fold the negative half of the real cepstrum onto the positive
    # half for a minimum-phase filter. No extra latency in the player.
    cepstrum = irfft(db*np.log(10)/20)
    cepstrum[1:n//2] *= 2
    cepstrum[n//2+1:] = 0
    taps = irfft(np.exp(rfft(cepstrum)))[:n//2]
    h = signal.oaconvolve(h, taps[:, None], axes=0)[:len(h)]
    # The refit leaves a shoulder in the 1 kHz decay. Ease it down
    # before the diffuse tail, preserving the first 21 ms.
    band = window(rfftfreq(32768, 1/rate), 490, 730, 1380, 1760)
    body = irfft(rfft(h, 32768, axis=0)*band[:, None], axis=0)[:len(h)]
    return h + (gain(-1.5)-1)*body*window(time_ms(h, rate), 21, 34, 52, 77)[:, None]


def ambient(h, rate, coherence):
    """Isolate the diffuse field before fitting it so the retained bass cannot leak in."""
    start = DIRECT[rate] + 80*rate//1000
    f = rfftfreq(65536, 1/rate)
    band = window(f, 265, 415, 14500, 17800)
    field = irfft(rfft(h, 65536, axis=0)*band[:, None], axis=0)[start:len(h)]
    tail = field.copy()
    shape_ambient(tail, rate, coherence)
    # Restore the separately calibrated centre and difference levels after
    # averaging the overlapping windows. Keep the first 80 ms unchanged.
    mix = fade(np.arange(len(tail))*1000/rate, 0, 3)
    levels = gain(np.array([9.5, 9.5, 3, 3]))
    delta = np.zeros_like(h)
    delta[start:] = mid_side(mid_side(tail) * (1+mix[:, None]*(levels-1))) - field
    protect_bass(delta, rate, 80)
    h += delta


def shape_ambient(tail, rate, coherence):
    """Match the diffuse field across frequency and time, for any stereo pan."""
    n = 4096
    f = rfftfreq(n, 1/rate)
    mask = window(f, 310, 460, 12000, 15500)[:, None]
    length = 80*rate//1000
    t = np.arange(length)*1000/rate
    analysis = window(t, 0, 10, 56, 80)[:, None]
    apply = window(t, 0, 5, 36, 72)[:, None]

    def correction(frame, bands, ears, index, fraction):
        y = rfft(frame * analysis, n, axis=0)
        # Cross-spectra of LL, LR, RL, RR. Keep the speakers' covariance
        # averaged over ears. Give each speaker pair the same ear relationship,
        # so a centred input and even a phase-shifted pan share the target.
        cross = y.conj()[:, :, None] * y[:, None, :]
        field = (bands @ cross.reshape(len(f), 16)).reshape(-1, 4, 4)
        speakers = .5 * (field[:, ::2, ::2] + field[:, 1::2, 1::2])
        target = np.einsum('fij,fab->fiajb', speakers, ears).reshape(field.shape)

        # A bounded step towards the target, normalized for total band power.
        # Avoid inverting a nearly singular field in a quiet or narrow band.
        power = field.trace(axis1=1, axis2=2).real[:, None, None]
        step = 2*(target-field) / np.maximum(power, 1e-20)
        size = np.linalg.norm(step, axis=(1, 2), keepdims=True)
        mix = np.eye(4) + step * (.22 / np.maximum(size, .22))
        after = (mix @ field @ mix).trace(axis1=1, axis2=2).real[:, None, None]
        mix *= np.sqrt(power / np.maximum(after, 1e-20))
        delta = mix - np.eye(4)
        matrix = delta[index] + fraction * (delta[index+1] - delta[index])
        adjusted = np.einsum('fi,fij->fj', y, matrix)
        return irfft(adjusted * mask, axis=0)[:length] * apply

    # Analyse overlapping 80 ms windows every 5 ms so the loudest part
    # cannot hide an imbalance later on. Refine the onset separately.
    hop = round(rate/200)
    for count, width, passes in [(30, .24, 54), (1, .22, 8)]:
        hz, bands = auditory_bands(f, width)
        rho = np.interp(hz, rfftfreq(1024, 1/44100), coherence)
        ears = np.ones((len(hz), 2, 2))
        ears[:, 0, 1] = ears[:, 1, 0] = rho
        index = np.clip(np.searchsorted(hz, f)-1, 0, len(hz)-2)
        fraction = np.clip((f-hz[index]) / (hz[index+1]-hz[index]), 0, 1)[:, None, None]
        frames = [slice(i*hop, i*hop+length) for i in range(count)]
        weight = np.zeros((len(tail), 1))
        for frame in frames:
            weight[frame] += apply
        # Average overlapping corrections without undoing the edge tapers.
        weight = np.maximum(weight, 1)
        for _ in range(passes):
            change = np.zeros_like(tail)
            for frame in frames:
                change[frame] += correction(tail[frame], bands, ears, index, fraction)
            tail += change / weight


def write(path, rate, h):
    # Four little-endian floats per frame in the same order as DSE 1.0.
    data = h.astype('<f4').tobytes()
    header = struct.pack('<4sI8sIHHIIHH4sII4sI', b'RIFF', 48 + len(data), b'WAVEfmt ',
                         16, 3, 4, rate, 16*rate, 16, 32, b'fact', 4, len(h), b'data', len(data))
    path.write_bytes(header + data)
    checksum = 0
    for word, in struct.iter_unpack('<I', data):
        checksum = (33*checksum + word) & 0xffffffff
    return checksum


def prepare(path):
    head, coherence = directions(path)
    classic = {}
    for rate, digest in CLASSIC.items():
        data = checked(HERE/f'surround-{rate}.wav', digest)
        classic[rate] = np.frombuffer(data, '<f4', offset=56).reshape(-1, 4).astype(float)

    # Fit at 44.1 kHz in playback units, then store in the same units as
    # DSE 1.0. The player already accounts for the tap density at 48 kHz.
    change = reflections(classic[44100] * .5012, head) / .5012
    rooms = {}
    for rate, h in classic.items():
        delta = change
        if rate == 48000:
            delta = signal.resample_poly(change, 160, 147, axis=0, window=('kaiser', 12.0))[:len(h)]
            delta[:DIRECT[rate] + 96] = 0  # remove resampler leakage into the direct sound
        rooms[rate] = h + delta
    balance(rooms, classic)
    for rate, h in rooms.items():
        ambient(h, rate, coherence)
    bass(rooms)
    correction = pan_balance(rooms[44100]*.5012) / .5012
    rooms[44100] += correction
    rooms[48000] += signal.resample_poly(correction, 160, 147, axis=0,
                                        window=('kaiser', 12.0))[:len(rooms[48000])]
    for rate, h in classic.items():
        gain_at_rate = .5012 * 44100/rate
        out = (voicing(rooms[rate]*gain_at_rate, rate) / gain_at_rate).astype('<f4')
        peaks = np.argmax(abs(out), axis=0)
        assert np.array_equal(peaks, np.argmax(abs(h), axis=0))
        assert out.shape == h.shape and np.max(abs(out)) < 1
        file = HERE/f'room-x-{rate}.wav'
        checksum = write(file, rate, out)
        print(file.name, len(out), 'frames, peaks', *peaks, hex(checksum))


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
