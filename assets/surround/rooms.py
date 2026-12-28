"""Shared input and output for the offline listening room fit."""
from hashlib import sha256
import struct

def checked(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'Unexpected measurement: {path}')
    return data


def gain(db):
    return 10**(db/20)


def write(path, rate, h):
    # Four little-endian floats per frame in speaker-to-ear order LL, LR, RL, RR.
    data = h.astype('<f4').tobytes()
    header = struct.pack('<4sI8sIHHIIHH4sII4sI', b'RIFF', 48 + len(data), b'WAVEfmt ',
                         16, 3, 4, rate, 16*rate, 16, 32, b'fact', 4, len(h), b'data', len(data))
    path.write_bytes(header + data)
    checksum = 0
    for word, in struct.iter_unpack('<I', data):
        checksum = (33*checksum + word) & 0xffffffff
    return checksum
