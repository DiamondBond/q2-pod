"""Generate the DSE X listening room offline. See room-notice.txt for inputs."""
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

from mirror import DIRECT, fade, time_ms, window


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


def reflection_loss(h, t, n, f, hz, bands):
    """Match early interaural correlation without pulling the image to one side."""
    # First 80 ms. Measure the centre and difference at zero lag and
    # the two hard pans at the existing direct sound's ±12-frame lag.
    use = (f >= 220) & (f <= 3100)
    weight = bandpass(f[use], 500, 1500)[:, None]**2
    phase = np.exp(2j*np.pi*f[use, None]*np.array([0, 0, 12, -12])/44100)
    early = rfft(mid_side(h) * (1-fade(t, 78, 83))[:, None], n, axis=0)[use]
    mirror = 60 * window(hz, 400, 750, 13000, 15600)**2 / len(hz)

    def loss(x, delta, dx):
        paths = early + delta[use]
        y = np.column_stack((paths, mid_side(paths)))
        l, r = y[:, ::2], y[:, 1::2]
        p, q = (np.sum(weight * abs(ear)**2, axis=0) for ear in (l, r))
        norm = np.sqrt(p*q)
        rho = np.sum((l.conj()*r*phase).real * weight, axis=0) / norm
        error = rho - [.93, -.91, .755, .755]
        residual = error * [450, 315, 450, 450]
        grad = np.empty_like(y)
        grad[:, ::2] = .5*weight*residual * (r*phase/norm - rho*l/p)
        grad[:, 1::2] = .5*weight*residual * (l*phase.conj()/norm - rho*r/q)
        dx[use] += grad[:, :4] + mid_side(grad[:, 4:])

        # Match LL to RR and LR to RL in each band, retaining pan contrast.
        speakers = mid_side(x)
        power = bands @ abs(speakers)**2
        diff = np.log(power[:, :2] / power[:, 3:1:-1])
        penalty = diff * mirror[:, None]
        slope = np.column_stack((penalty, -penalty[:, ::-1]))
        dx += mid_side((bands.T @ (slope / power)) * speakers)
        return error @ residual + np.sum(diff * penalty)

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
    windows = np.column_stack((window(t, 1.8, 2.2, 14.8, 15.2), window(t, 14.8, 15.2, 44.8, 45.2)))

    def energy(y):
        return y[:, ::2]**2 + y[:, 1::2]**2

    # Rows are 2–15 and 15–45 ms. Columns are centre and difference.
    spectrum = rfft(base, axis=0)
    direct = energy(irfft(spectrum * voice, axis=0))[:early].sum(axis=0)
    target = direct * 10**(np.array([[-9.8, -8.2], [-16.4, -18.6]]) / 10)
    # Limit individual reflections at each speaker as well as total energy.
    bound = 10**(-18/10) * energy(mid_side(irfft(spectrum * bright, axis=0)))[:early].max(axis=0)

    def loss(change, taps):
        data = base.copy()
        data[:count] += change
        z = rfft(data, axis=0)
        y = irfft(z * voice, axis=0)
        diff = (windows.T @ energy(y)) / target - 1
        residual = diff * [[1.45, 1.4], [.9, .8]]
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


def bass_projection(envelope):
    """Remove bass inside the fit so the tone and spatial terms see the same correction."""
    use = envelope[:, 0] > 0
    n = use.sum()
    width = 250*n/44100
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
        # Fit the centre more tightly than the side, including the gradual
        # reduction in treble energy as the room gets shorter.
        use = (hz >= 500) & (hz < 14000)
        strength = .86 + .14*fade(hz, 450, 1100)
        for i, amount in [(0, 1), (1, .65)]:
            db = 10*np.log10(target[:, i])
            target[:, i] *= gain(2*amount*strength * (db[use].mean() - db))
        target[:, 0] *= gain(-.8*fade(hz, 2100, 3750))
        target[:, 6] = 0
        weights = np.column_stack([21/p, 4.16/q, 10/p, 6/q, 6.2/total,
                                   3.08/total/(1 - .92*contrast**2), 10*(1-fade(hz, 1150, 2300))/p])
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
    times = (2, 4, 14, 36) if flatten else (7, 14, 55, 115)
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
                      options={'ftol': 1e-7 if flatten else 1e-12, 'gtol': 5e-7, 'maxiter': 4000 if flatten else 1400, 'maxcor': 8})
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


def balance(rooms, classic):
    """Shorten the existing reflections, then refit their tone and direction."""
    reference = rooms[44100] * gain(-.76)
    for rate, h in rooms.items():
        # Smoothly increase the loss per second towards the treble.
        t = np.maximum(time_ms(h, rate)-6, 0)
        elapsed = (t + 4*np.expm1(-t/4))/1000
        onset = 1 - np.exp(-(t/18)**2)
        f = rfftfreq(65536, 1/rate)
        spectrum = rfft(h, 65536, axis=0)
        edges = [fade(f, a, b) for a, b in [(275, 400), (540, 1000), (1350, 3000), (3800, 8300)]]
        for i, (slope, depth) in enumerate([(185, 4), (240, 6.5), (315, 4), (365, 3)]):
            band = edges[i] - edges[i+1] if i+1 < len(edges) else edges[i]
            taps = irfft(spectrum * band[:, None], axis=0)[:len(h)]
            h += taps * (gain(-slope*elapsed - depth*onset)-1)[:, None]
        delta = h - classic[rate]
        protect_bass(delta, rate, 2)
        h[:] = classic[rate] + delta

    mask = window(rfftfreq(65536, 1/44100), 270, 475, 13200, 16500)
    change = fit(reference, rooms[44100]-reference, mask, time_ms(reference, 44100), flatten=True)
    for rate, h in rooms.items():
        delta = change
        if rate == 48000:
            delta = signal.resample_poly(change, 160, 147, axis=0, window=('kaiser', 12.0))
        section = slice(*np.searchsorted(time_ms(h, rate), [2, 36]))
        h[section] += delta[section]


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
    levels = gain(np.array([7.5, 7.5, 2, 2]))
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
    for rate, h in classic.items():
        ambient(rooms[rate], rate, coherence)
        out = rooms[rate].astype('<f4')
        peaks = np.argmax(abs(out), axis=0)
        assert np.array_equal(peaks, np.argmax(abs(h), axis=0))
        assert out.shape == h.shape and np.max(abs(out)) < 1
        file = HERE/f'room-x-{rate}.wav'
        checksum = write(file, rate, out)
        print(file.name, len(out), 'frames, peaks', *peaks, hex(checksum))


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
