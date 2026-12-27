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


def reflection_loss(reference, t, n, f, hz, bands):
    """Keep the room's width and the direction of a panned reflection through the tone fit."""
    # Sum and difference at the ears, separately for mid and side inputs.
    ears = np.array([[1, 1, 0, 0], [1, -1, 0, 0],
                     [0, 0, 1, 1], [0, 0, 1, -1]]) * np.sqrt(.5)
    paths = mid_side(reference)
    field = rfft((paths @ ears) * window(t, 14, 15, 78, 82)[:, None], n, axis=0)
    ranges = np.stack([window(f, 490, 700, 3200, 3900), window(f, 4400, 5700, 11500, 12900)])
    energy = ranges @ abs(field)**2
    level = (.6 / energy)**2

    # For each speaker, preserve the complex ear cross-spectrum relative
    # to the power at both ears. Exclude the direct arrival from this term.
    def pair(x):
        speakers = mid_side(x)
        return speakers[:, ::2], speakers[:, 1::2]

    early = rfft(paths * window(t, 1, 2, 78, 82)[:, None], n, axis=0)
    band = bands[(hz > 320) & (hz < 4000)]
    l, r = pair(early)
    power = band @ (abs(l)**2 + abs(r)**2)
    ratio = (band @ (2*l.conj()*r)) / power
    weight = (.7 / power)**2 / len(power)

    def loss(delta, dx):
        x = field + delta @ ears
        diff = ranges @ abs(x)**2 - energy
        dx += ((ranges.T @ (level * diff)) * x) @ ears
        l, r = pair(early + delta)
        err = band @ (2*l.conj()*r) - ratio * (band @ (abs(l)**2 + abs(r)**2))
        cross = band.T @ (weight * err)
        share = band.T @ (weight * (err.conj() * ratio).real)
        grad = np.stack((cross.conj()*r - share*l, cross*l - share*r), axis=2)
        dx += mid_side(grad.reshape(len(f), 4))
        return np.sum(level * diff**2) + np.sum(weight * abs(err)**2)

    return loss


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
    hz, bands = auditory_bands(f, .24 if flatten else .38)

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
        # Aim towards each response's own geometric mean. Ease off in
        # the treble where the two ears' individual peaks help locate a sound.
        use = (hz >= 500) & (hz < 14000)
        strength = (.85 + .15*fade(hz, 450, 1100)) * (1 - .5*fade(hz, 1800, 4500))
        for i, amount, offset in [(0, .95, .15), (1, .7, -.1)]:
            db = 10*np.log10(target[:, i])
            target[:, i] *= gain(2*amount*strength * (db[use].mean() + offset - db))
        target[:, 6] *= target[:, 0]/p
        weights = np.column_stack([2.1/p, 1.6/q, 7/p, 4/q, 4.05/total,
                                   2.97/total/(1 - .92*contrast**2), phase])
        limits = (375, 500, 10700, 12750)
        spatial = reflection_loss(reference, t, n, f, hz, bands)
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
    detail = (.175 / (.7*smooth + .3*point))**2 * (curve / curve.sum())[:, None]
    penalty = (.25 if flatten else .08) / np.sum(reference**2)
    base = rfft(mid_side(reference + change), n, axis=0)
    times = (15, 21, 39, 45) if flatten else (7, 14, 55, 115)
    count = np.searchsorted(t, times[-1])
    envelope = window(t[:count], *times)[:, None]
    scale = mask[::8] * np.sqrt((rfftfreq(8192, 1/44100) + 300)/5400)

    def filtered(z):
        return irfft(rfft(z, 8192, axis=0) * scale[:, None], axis=0)[:count]

    def residual(z):
        # Keep the final correction strictly inside 15–45 ms, even after filtering.
        if flatten:
            return envelope * filtered(z.reshape(count, 4))
        return filtered(z.reshape(count, 4) * envelope)

    def loss(z):
        delta = rfft(residual(z), n, axis=0)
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
            value += spatial(delta, dx)
        taps = irfft(dx, axis=0)[:count] * n
        back = filtered(envelope * taps) if flatten else envelope * filtered(taps)
        return .5*value, back.ravel() + penalty*z

    result = minimize(loss, np.zeros(count*4), jac=True, method='L-BFGS-B',
                      options={'ftol': 1e-12, 'gtol': 5e-7, 'maxiter': 1400, 'maxcor': 8})
    if not result.success:
        raise RuntimeError(result.message)
    correction = mid_side(residual(result.x))
    if not flatten:
        correction *= window(t[:count], 2, 5, 103, 115)[:, None]
    change[:count] += correction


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
    fit(reference, change, mask, t)
    return change


def trim_decay(h, rate):
    """Trim centred vocals and side reflections independently at each ear."""
    f = rfftfreq(65536, 1/rate)
    t = time_ms(h, rate)

    def reduction(paths, band, envelope):
        spectrum = rfft(paths, 65536, axis=0) * window(f, *band)[:, None]
        # Gate after filtering and resampling to preserve taps outside the window.
        return irfft(spectrum, axis=0)[:len(h)] * envelope[:, None]

    centre, side = np.hsplit(mid_side(h), 2)
    vocal = window(t, 80, 100, 658, 678)
    voice = reduction(centre, (600, 1100, 6500, 11000), (1 - gain(-2.5)) * vocal)
    late = window(t, 80, 120, 658, 678)
    room = reduction(side, ROOM_BAND, (1 - gain(-3)) * late)
    # Ease the bright early reflections separately from the late decay.
    early = window(t, 45, 50, 75, 80)
    bright = (1 - gain(-.5)) * early + (1 - gain(-1.47)) * late
    room += reduction(side - room, (4000, 5000, *ROOM_BAND[2:]), bright)
    h -= mid_side(np.column_stack((voice, room)))
    # Ease the whole room down together, past the first arrivals that set direction.
    h -= reduction(h, ROOM_BAND, (1 - gain(-1.5)) * window(t, 15, 80, 658, 678))

    # Leave the hit alone. Shorten the lower-mid reflections between bass notes.
    centre, side = np.hsplit(mid_side(h), 2)
    body = reduction(centre, (300, 480, 950, 1350), (1 - gain(-.65)) * window(t, 80, 115, 658, 678))
    # Bring the ears 20% closer for a centred lead. Keep their sum and
    # the response to the stereo difference intact.
    body += reduction(centre - centre.mean(axis=1, keepdims=True), (300, 600, 3500, 5000),
                      .2 * window(t, 15, 18, 77, 80))
    spread = reduction(side, (300, 500, 1500, 2300), (1 - gain(-2.4)) * window(t, 50, 80, 658, 678))
    # Leave more space for a centred lead when the backing is already spread out.
    spread += reduction(side - spread, (1500, 1850, 3350, 4000),
                        (1 - gain(-1.5)) * window(t, 80, 105, 658, 678))
    h -= mid_side(np.column_stack((body, spread)))


def balance(rooms):
    """Adjust only the early reflections of the finished room, at both rates."""
    reference = rooms[44100] * .5012
    change = np.zeros_like(reference)
    mask = window(rfftfreq(65536, 1/44100), 370, 640, 10500, 12750)
    fit(reference, change, mask, time_ms(reference, 44100), flatten=True)
    change /= .5012
    for rate, h in rooms.items():
        delta = change
        if rate == 48000:
            delta = signal.resample_poly(change, 160, 147, axis=0, window=('kaiser', 12.0))
        # The short window can leak into the bass. Project out the sequences
        # most concentrated below 250 Hz, tapering the subtraction at both ends.
        t = time_ms(h, rate)
        section = slice(*np.searchsorted(t, [15, 45]))
        x = delta[section]
        bass = signal.windows.dpss(len(x), .030*250, 23)
        tapered = bass.T * window(t[section], 15, 18, 42, 45)[:, None]
        h[section] += x - tapered @ np.linalg.solve(bass @ tapered, bass @ x)


def shorten(tail, rate):
    """Bring the mid and treble decay towards 0.32 s without drying out the bass."""
    t = np.arange(len(tail))*1000/rate
    # Ease the extra decay rate in over 8 ms. Split only the existing tail.
    elapsed = t + 8*np.expm1(-t/8)
    f = rfftfreq(65536, 1/rate)
    body = rfft(tail, 65536, axis=0) * fade(f, 295, 425)[:, None]
    mid = body * fade(f, 500, 900)[:, None]
    high = mid * fade(f, 2700, 8100)[:, None]
    for band, slope in [(body-mid, 90), (mid-high, 130), (high, 75)]:
        tail += irfft(band, axis=0)[:len(tail)] * (gain(-slope*elapsed/1000)-1)[:, None]


def shape_ambient(tail, rate, coherence):
    """Match the diffuse field across frequency and time, for any stereo pan."""
    shorten(tail, rate)
    n = 4096
    f = rfftfreq(n, 1/rate)
    mask = window(f, 330, 530, 12000, 15500)[:, None]
    length = 80*rate//1000
    t = np.arange(length)*1000/rate
    analysis = (1 - fade(t, 56, 80))[:, None]
    apply = window(t, 0, 12, 36, 72)[:, None]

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
        mix = np.eye(4) + step * (.25 / np.maximum(size, .25))
        after = (mix @ field @ mix).trace(axis1=1, axis2=2).real[:, None, None]
        mix *= np.sqrt(power / np.maximum(after, 1e-20))
        delta = mix - np.eye(4)
        matrix = delta[index] + fraction * (delta[index+1] - delta[index])
        adjusted = np.einsum('fi,fij->fj', y, matrix)
        return irfft(adjusted * mask, axis=0)[:length] * apply

    # Analyse overlapping 80 ms windows every 10 ms so the loudest part
    # cannot hide an imbalance later on. Refine the onset in narrower bands.
    hop = rate//100
    for count, width, passes in [(24, .38, 16), (1, .24, 8)]:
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
        trim_decay(rooms[rate], rate)
    balance(rooms)
    for rate, h in classic.items():
        # The direct sound and every early reflection stay outside the fit.
        late = DIRECT[rate] + 80*rate//1000
        shape_ambient(rooms[rate][late:], rate, coherence)
        out = rooms[rate].astype('<f4')
        peaks = np.argmax(abs(out), axis=0)
        assert np.array_equal(peaks, np.argmax(abs(h), axis=0))
        assert out.shape == h.shape and np.max(abs(out)) < 1
        file = HERE/f'room-x-{rate}.wav'
        checksum = write(file, rate, out)
        print(file.name, len(out), 'frames, peaks', *peaks, hex(checksum))


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
