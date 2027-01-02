# Diamond Sound Engine™ (DSE). Copyright (c) 2026 Diamond Bond
# SPDX-License-Identifier: GPL-3.0-only
#
# Additional terms under GPLv3 section 7(b) and 7(c): preserve this notice
# and the line below in this material and in the Appropriate Legal Notices
# displayed by works containing it. Mark changed versions as changed, and
# do not misrepresent their origin.
#
# "Contains the Diamond Sound Engine (DSE) by Diamond Bond,
# https://github.com/DiamondBond/libdse"
"""Derive Stage from the released Spatial filters. See stage-notice.txt."""
from pathlib import Path

import numpy as np

from rooms import checked, gain, write


def response(suffix, digest):
    data = checked(Path(__file__).with_name(f'spatial{suffix}-48000.wav'), digest)
    return np.frombuffer(data, '<f4', offset=56).reshape(-1, 2, 2).astype(float)


def smooth(x):
    t = np.clip(x, 0, 1)
    return t*t*(3-2*t)


def front():
    h = response('', '1fbebe519304652dc45b32410f0745605055ce90b058d4f58e976403474863bc')
    near, far = h[:, 0].T
    mid, side = near+far, near-far
    # Turn the difference relative to the sum, keeping the sum unchanged.
    # Taper the first six taps and truncate to the existing direct response.
    m, s = np.fft.rfft([mid, side], n=8192)
    change = s*(np.exp(1j*(1.45-1)*np.angle(s/m))-1)
    side += np.fft.irfft(change)[:len(h)] * smooth(np.arange(len(h))/6)
    left = np.column_stack(((mid+side)*.5, (mid-side)*.5))
    return np.stack((left, left[:, ::-1]), axis=1)


def reflections():
    h = response('-room', 'ff06ff96151480c2121cf73f2791ae835b6da6ea4917861d319fd83523e76fc1')
    # Milliseconds from the direct arrival. Change only the early part
    # of the shared return, leaving its late tail at the original level.
    t = (np.arange(len(h))-20)/48
    early = smooth((t-2.5)/1.5)*smooth((80-t)/20)
    common = (h[:, 0]+h[:, 1])*.5
    side = (gain(.75)-1)*((h[:, 0]-h[:, 1])*.5)
    wide = h + np.stack((side, -side), axis=1)
    return wide + ((gain(3)-1)*early[:, None]*common)[:, None, :]


if __name__ == '__main__':
    for suffix, taps in (('', front()), ('-room', reflections())):
        wav = Path(__file__).with_name(f'stage{suffix}-48000.wav')
        print(wav.name, f'0x{write(wav, 48000, taps):08x}')
