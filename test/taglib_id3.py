#!/usr/bin/env python3
"""TagLib's readers of ID3v2, APEv2, DSDIFF, WavPack, FLAC and MP4 files, run by test/hci_emu.py's Emu: a small MIPS program reads each case's title, artist, album and
cover through the build's libtag_c and libtag, with the real ld.so and libc of the same image. The image is the build's
rootfs.squashfs, whose libraries carry tools/build.py's patch_id3_frames; --stock reads stock.squashfs instead, which must
fail. Each case's text and cover bytes must read as written; the frame orders are the issue's (#685), and an APEv2 tag over 30 MB is none.
More parts than patch_counts allows aren't read. A length that leads back to bytes already read ends the read (patch_lengths); stock never ends it, or copies the rest again and again. Usage:
test/taglib_id3.py BUILD_DIR [--stock]"""
import itertools, pathlib, struct, subprocess, sys, tempfile, zlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]/'tools'))
from build import FLAGS
import hci_emu


class Emu(hci_emu.Emu):
    """One block of over 64 MB ends the reader, as it would demo, which has little more."""
    def ensure(self, at, size):
        if size > 64 << 20: raise RuntimeError(f'{size >> 20} MB at once')
        super().ensure(at, size)

    def sys_brk(self, at, *rest):  # and so do as many small ones
        if at - self.__dict__.setdefault('heap', self.brk) > 64 << 20: raise RuntimeError('64 MB in small blocks')
        return super().sys_brk(at, *rest)


ARGS = [a for a in sys.argv[1:] if a != '--stock']
BUILD = pathlib.Path(ARGS[0]) if ARGS else None
STOCK = '--stock' in sys.argv
AUDIO = b'\xff\xfb\x90\0' + bytes(400)  # one MPEG frame: the file is an MP3, not just a tag
# Each tag's text, then the cover's bytes, one hex line each: hex keeps every byte exact through the emulator's log.
DRIVER = r'''
int printf(const char *, ...); int fflush(void *);
void *taglib_file_new(const char *); void *taglib_file_tag(void *);
char *taglib_tag_title(void *), *taglib_tag_artist(void *), *taglib_tag_album(void *), *taglib_tag_genre(void *);
void *taglib_complex_property_get(void *, const char *);
struct pic { char *mime, *desc, *type, *data; unsigned size; };
void taglib_picture_from_complex_property(void *, struct pic *);
int taglib_album_picture(const char *, const char *, int, int);
static void hex(const unsigned char *p, unsigned n) {
    for (unsigned i = 0; i < n; i++) printf("%02x", p[i]);
    printf("\n");
}
static void text(const char *s) {
    unsigned n = 0;
    while (s[n]) n++;
    hex((const unsigned char *)s, n);
}
static void used(void) { volatile char a[16384]; for (unsigned i = 0; i < sizeof a; i++) a[i] = 0xa5; }  // a stack as a thread's own work leaves it
int main(int argc, char **argv) {
    used();
    if (argc > 2) {  // the cover, as demo asks for it, a JPEG of 1 MB at most or a PNG of 6: 1 for a PNG, 2 for a JPEG, in /tmp/.tmp_picture
        printf("%d\n", taglib_album_picture(argv[1], "", 1 << 20, 6 << 20));
        fflush(0);
        return 0;
    }
    void *f = taglib_file_new(argv[1]), *t = f ? taglib_file_tag(f) : 0;
    if (!t) return 3;
    void **p = taglib_complex_property_get(f, "PICTURE");
    struct pic d = { 0 };
    while (p && *p && p[1]) p++;  // the last one
    if (p) taglib_picture_from_complex_property(p, &d);
    text(taglib_tag_title(t));
    text(taglib_tag_artist(t));
    text(taglib_tag_album(t));
    hex((const unsigned char *)d.data, d.size);
    text(taglib_tag_genre(t));
    fflush(0);
    return 0;
}
'''


def syncsafe(n): return bytes([n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127])
IMG = bytes(range(256)) * 8


def frame(v, fid, body):
    if v == 2: return fid + struct.pack('>I', len(body))[1:] + body
    return fid + (syncsafe(len(body)) if v == 4 else struct.pack('>I', len(body))) + b'\0\0' + body


def text(v, fid, s): return frame(v, fid.encode(), b'\0' + s.encode('latin-1'))


def pic(v): return frame(2, b'PIC', b'\0JPG\3cover\0' + IMG) if v == 2 else frame(v, b'APIC', b'\0image/jpeg\0\3cover\0' + IMG)


def tag(v, frames, flags=0, ext=b'', pad=64):
    body = ext + b''.join(frames) + bytes(pad)
    return b'ID3' + bytes([v, 0, flags]) + syncsafe(len(body)) + body


def cases():
    for v, flag in ((3, 0x40), (4, 4)):
        title = text(v, 'TIT2', 'Hidden')
        data = tag(v, [title[:9] + bytes([flag]) + title[10:], text(v, 'TPE1', 'Art')])
        yield f'v2.{v} encrypted title', data, dict(title='', artist='Art', album='', cover=b'')
    rows = [  # the issue's five frame orders, each with a v2.2 PIC among them
        ([('TT2', 'Song'), ('TP1', 'Art'), ('TAL', 'Album'), ('TYE', '2024'), 'PIC', ('TCO', 'Rock')], ('Song', 'Art', 'Album')),
        ([('TT2', 'Song'), ('TAL', 'Album'), ('TYE', '2024'), 'PIC', ('TP1', 'Art'), ('TCO', 'Rock')], ('Song', 'Art', 'Album')),
        ([('TCO', 'Rock'), ('TRK', '1'), ('COM', 'x'), 'PIC', ('TAL', 'Album'), ('TP1', 'Art')], ('', 'Art', 'Album')),
        ([('TT2', 'Song'), ('TCO', 'Rock'), 'PIC', ('TP1', 'Art'), ('TP2', 'Band')], ('Song', 'Art', '')),
        ([('TT2', 'Song'), ('TP1', 'Art'), ('TAL', 'Album'), ('TCO', 'Rock'), ('COM', 'x')], ('Song', 'Art', 'Album')),
    ]
    for k, (order, want) in enumerate(rows):
        frames = [pic(2) if x == 'PIC' else text(2, *x) for x in order]
        yield f'v2.2 issue row {k + 1}', tag(2, frames), dict(zip(('title', 'artist', 'album'), want), cover=IMG if 'PIC' in order else b'')
    v4 = [text(4, 'TIT2', 'Song'), frame(4, b'WCOM', b''), text(4, 'TPE1', 'Art'), text(4, 'TALB', 'Album')]
    yield 'v2.4 empty WCOM', tag(4, v4), dict(title='Song', artist='Art', album='Album', cover=b'')
    yield 'v2.4 empty WCOM then padding', tag(4, [text(4, 'TIT2', 'Song'), frame(4, b'WCOM', b'')], pad=200), dict(title='Song', artist='', album='', cover=b'')
    yield 'v2.4 empty WCOM, PIC after', tag(4, [text(4, 'TIT2', 'Song'), frame(4, b'WCOM', b''), pic(4), text(4, 'TPE1', 'Art')]), dict(title='Song', artist='Art', album='', cover=IMG)
    for n in range(5):
        yield f'v2.2 PIC of {n} bytes', tag(2, [text(2, 'TT2', 'Song'), frame(2, b'PIC', bytes(n)), text(2, 'TP1', 'Art')]), dict(title='Song', artist='Art', album='', cover=b'')
    body = b''.join([text(3, 'TIT2', 'Song'), text(3, 'TPE1', 'Art\xffist'), text(3, 'TALB', 'Album')]) + bytes(64)
    body = body.replace(b'\xff', b'\xff\x00')  # whole-tag unsynchronisation, flag 0x80
    yield 'v2.3 unsynchronised', b'ID3\x03\x00\x80' + syncsafe(len(body)) + body, dict(title='Song', artist='Art\xffist', album='Album', cover=b'')
    yield 'v2.4 extended header', tag(4, [text(4, 'TIT2', 'Song'), text(4, 'TPE1', 'Art'), text(4, 'TALB', 'Album')], flags=0x40, ext=syncsafe(6) + b'\x01\x00'), dict(title='Song', artist='Art', album='Album', cover=b'')
    part = frame(3, b'CHAP', b'c1\0' + bytes(16) + text(3, 'TIT2', 'Part'))
    contents = frame(3, b'CTOC', b'toc\0\3\1c1\0' + text(3, 'TIT2', 'Parts'))
    book = [text(3, 'TIT2', 'Song'), part, contents, text(3, 'TALB', 'Album'), pic(3)]
    yield 'chapters', tag(3, book), dict(title='Song', artist='', album='Album', cover=IMG)
    for fid, head in (b'CHAP', bytes(17)), (b'CTOC', b'\0\3\0'):  # each in the one before, 30,000 deep: the reader took a stack frame for each
        deep = b''.join(fid + struct.pack('>I', n * (10 + len(head)) - 10) + b'\0\0' + head for n in range(30000, 0, -1))
        yield f'{fid.decode()} in itself', tag(3, [text(3, 'TIT2', 'Song'), deep, text(3, 'TALB', 'Album')]), dict(title='Song', artist='', album='Album', cover=b'')
    yield 'frame past the tag', tag(4, [text(4, 'TIT2', 'Song'), b'TPE1' + syncsafe(900) + b'\0\0\0Art']), dict(title='Song', artist='', album='', cover=b'')
    yield 'data length indicator, size 4', tag(4, [text(4, 'TIT2', 'Song'), b'TRCK' + syncsafe(4) + b'\0\x01' + bytes(4), text(4, 'TPE1', 'Art')]), dict(title='Song', artist='Art', album='', cover=b'')


def ape(size=0):
    """An APEv2 tag at a file's end with one item, a title: of size bytes in all, its footer's 32 among them, or as few
    as it takes. A larger one has a second item, binary as a cover is, for the rest."""
    item = lambda key, value, kind=0: struct.pack('<2I', len(value), kind) + key + b'\0' + value
    items = [item(b'Title', b'Ape song')]
    if size: items.append(item(b'Rest', bytes(size - 32 - len(items[0]) - len(item(b'Rest', b''))), 2))
    body = b''.join(items)
    return body + b'APETAGEX' + struct.pack('<4I', 2000, len(body) + 32, len(items), 0) + bytes(8)


def genres():
    """A genre as written, and as read: codes in brackets are ID3v1's genres, in a text of 4,096 characters at most."""
    for written, read in (('Rock', 'Rock'), ('(17)', 'Rock'), ('(17)Rock', 'Rock'), ('(4)(17)', 'Disco / Rock'), ('((text)', ''), ('Rock (17)', 'Rock (17)'), ('', ''),
                          ('(17)' * 1024, 'Rock'), ('(17)' * 1024 + '(', '(17)' * 1024 + '('), ('x' * 5000, 'x' * 5000)):
        yield f'genre {written[:12]!r} of {len(written)}', tag(4, [text(4, 'TCON', written)]), read


APE_MAX = (30 << 20) + 32  # a tag's items and its footer


def ape_cases():
    yield 'APEv2 tag', ape(), 'Ape song'
    yield 'APEv2 tag of the most', ape(APE_MAX), 'Ape song'
    yield 'APEv2 tag a byte over', ape(APE_MAX + 1), ''


def chunk(name, body, size=None):
    """A DSDIFF chunk: a 64-bit size, body's unless given."""
    return name + struct.pack('>q', len(body) if size is None else size) + body


def dff(*chunks): return chunk(b'FRM8', b'DSD ' + b''.join(chunks))


def wavpack(size, samples=0):
    """A WavPack block of size bytes after its first 8: samples of 16-bit stereo at 44.1 kHz, the first and last of its frame."""
    return b'wvpk' + struct.pack('<IHBBIIIII', size & 0xffffffff, 0x410, 0, 0, samples, 0, samples, 9 << 23 | 0x1801, 0) + bytes(max(size - 24, 0))


def opus(pages):
    """An Opus file whose comment fills so many pages of 65,307 bytes, its title and artist first."""
    text = b'OpusTags' + struct.pack('<3I', 0, 2, 10) + b'TITLE=Song' + struct.pack('<I', 10) + b'ARTIST=Art'
    parts = [(2, b'OpusHead\1\2' + struct.pack('<HIHB', 312, 48000, 0, 0))]  # each page's flags (2 the first, 1 in the middle of a packet) and bytes
    parts += [(i > 0, text if not i else b'') for i in range(pages)]
    data = bytearray()
    for i, (flags, part) in enumerate(parts):
        size = len(part) if not i else 65025 - (i == pages)  # the last piece of 254 ends the packet
        laces = b'\xff' * (size // 255) + bytes([size % 255] if size % 255 else [])
        data += b'OggS\0' + bytes([flags]) + bytes(8) + struct.pack('<3IB', 1, i, 0, len(laces)) + laces + part.ljust(size, b'\0')
    return data


def flac(*fields, first=34):
    """A FLAC of a STREAMINFO and a comment block of 4 KB: (length, text) fields and a count of 1,000. first: the size
    its STREAMINFO is said to be."""
    body = (struct.pack('<II', 0, 1000) + b''.join(struct.pack('<I', n) + text for n, text in fields)).ljust(4096, b'\0')
    info = struct.pack('>HH', 4096, 4096) + bytes(6) + bytes([0x0a, 0xc4, 0x42, 0xf0]) + struct.pack('>I', 44100) + bytes(16)
    return b'fLaC' + struct.pack('>I', first) + info + struct.pack('>I', 0x84 << 24 | len(body)) + body


def m4a(title, more=b'', cover=None):
    """An M4A whose title item holds title, with more atoms before its tags, with a freeform item of a 3-letter name (its name atom is 15 bytes) and an artist, and the data atoms of a cover."""
    box = lambda name, body: struct.pack('>I', len(body) + 8) + name + body
    data = lambda text: box(b'data', struct.pack('>II', 1, 0) + text)
    free = box(b'----', box(b'mean', bytes(4) + b'com.apple.iTunes') + box(b'name', bytes(4) + b'BPM') + data(b'120'))
    ilst = box(b'ilst', (box(b'covr', cover) if cover else b'') + box(b'\xa9nam', title(data)) + free + box(b'\xa9ART', data(b'Art')))
    meta = box(b'meta', bytes(4) + box(b'hdlr', bytes(8) + b'mdirappl' + bytes(9)) + ilst)
    return box(b'ftyp', b'M4A \0\0\0\0M4A mp42isom') + box(b'moov', box(b'mvhd', bytes(100)) + more + box(b'udta', meta)) + box(b'mdat', bytes(16))


SHORT_ATOM = struct.pack('>I', 12) + b'data' + struct.pack('>I', 1)  # a data atom without its last 4 bytes


JPG, PNG = b'\xff\xd8\xff\xe0' + IMG, b'\x89PNG\r\n\x1a\n' + IMG


def art_cases():
    """(name, file, bytes, kind and picture) for Shanling's cover reader: a picture with the encryption flag is read as it is, so a scrambled one is none."""
    def cover(v, flags=0, image=JPG, packed=False, scrambled=False):
        body = b'\0image/' + (b'png' if image is PNG else b'jpeg') + b'\0\3cover\0' + image
        if packed: body = struct.pack('>I', len(body)) + zlib.compress(body)
        if scrambled: body = bytes(b ^ 0x5a for b in body)
        return b'APIC' + (syncsafe(len(body)) if v == 4 else struct.pack('>I', len(body))) + bytes([0, flags]) + body
    part = lambda name, body, order='<': name + struct.pack(order + 'I', len(body)) + body + bytes(len(body) & 1)
    def files(song):
        yield 'a.mp3', song + AUDIO
        yield 'a.wav', part(b'RIFF', b'WAVE' + part(b'fmt ', struct.pack('<HHIIHH', 1, 2, 44100, 176400, 4, 16)) + part(b'data', bytes(16)) + part(b'id3 ', song))
        yield 'a.aiff', part(b'FORM', b'AIFF' + part(b'COMM', struct.pack('>HIHHQ', 2, 4, 16, 0x400e, 0xac44 << 48), '>') + part(b'SSND', bytes(24), '>') + part(b'ID3 ', song, '>'), '>')
        about = b'fmt ' + struct.pack('<Q6IQ2I', 52, 1, 0, 2, 2, 2822400, 1, 32768, 4096, 0)
        sound = b'data' + struct.pack('<Q', 12 + 8192) + bytes(8192)
        at = 28 + len(about) + len(sound)
        yield 'a.dsf', b'DSD ' + struct.pack('<3Q', 28, at + len(song), at) + about + sound + song
    for what, v, frame, want in (('a JPEG', 4, cover(4), (2, JPG)), ('a PNG', 3, cover(3, image=PNG), (1, PNG)), ('a compressed one', 3, cover(3, 0x80, packed=True), (2, JPG)),
                                 ('one marked as encrypted', 4, cover(4, 4), (2, JPG)), ('one marked as encrypted', 3, cover(3, 0x40), (2, JPG)),
                                 ('an encrypted one', 4, cover(4, 4, scrambled=True), (0, b'')), ('an encrypted one', 3, cover(3, 0x40, scrambled=True), (0, b''))):
        for file, data in files(tag(v, [text(v, 'TIT2', 'Song'), frame])):
            yield f'{file}, a cover: {what}, v2.{v}', file, data, want


def length_cases():
    """(name, file, bytes, title and artist), with None where the file is refused: a true length of each kind, then one that leads back."""
    prop = chunk(b'PROP', b'SND ' + chunk(b'FS  ', struct.pack('>I', 2822400)))
    diin = chunk(b'DIIN', chunk(b'DITI', struct.pack('>I', 4) + b'Song') + chunk(b'DIAR', struct.pack('>I', 3) + b'Art') + b'\0')
    back, data = chunk(b'ABCD', b'', -12), chunk(b'DSD ', bytes(64))
    yield 'DSDIFF', 'a.dff', dff(prop, diin, data), ('Song', 'Art')
    for name, body in (('root', dff(diin, back)), ('PROP', dff(diin, chunk(b'PROP', b'SND ' + back + bytes(40)), data)),
                       ('DIIN', dff(prop, chunk(b'DIIN', back + bytes(40)), data)), ('DST', dff(prop, diin, chunk(b'DST ', back + bytes(40))))):
        yield f'DSDIFF, a negative size in {name}', 'a.dff', body, None
    more = lambda n: chunk(b'A ~z', b'') * n  # a name of the least and the greatest character
    for n, want in (4096, ('Song', 'Art')), (4097, None):
        yield f'DSDIFF, {n} chunks', 'a.dff', dff(prop, diin, data, more(n - 3)), want
        yield f'DSDIFF, {n} chunks in PROP', 'a.dff', dff(diin, chunk(b'PROP', b'SND ' + more(n)), data), want
        yield f'DSDIFF, {n} chunks in two PROP', 'a.dff', dff(diin, chunk(b'PROP', b'SND ' + more(4000)), chunk(b'PROP', b'SND ' + more(n - 4000)), data), want
        yield f'DSDIFF, {n} chunks in DIIN', 'a.dff', dff(prop, chunk(b'DIIN', diin[12:] + more(n - 2)), data), want
    for c in b'\x1f\x7f\x80':
        bad = chunk(bytes([65, c, 66, 67]), b'')
        for name, body in ('a name', dff(prop, diin, bad, data)), ('PROP, a name', dff(diin, chunk(b'PROP', b'SND ' + bad), data)), ('DIIN, a name', dff(prop, chunk(b'DIIN', bad), data)):
            yield f'DSDIFF, {name} with {c:#x}', 'a.dff', body, None
    yield 'WavPack', 'a.flac', wavpack(24) + wavpack(64, 44100) + ape(), ('Ape song', '')
    yield 'WavPack, a size that wraps to 0', 'a.flac', wavpack(-8) + ape(), ('Ape song', '')
    for n in 30 << 20, (30 << 20) + 2, 65 << 20:  # the first is all that one read may be; a size after the name ends the list
        info = b'INFOINAM' + struct.pack('<I', 4) + b'SongJUNK' + b'\xff' * 4
        body = b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 2, 44100, 176400, 4, 16) + b'LIST' + struct.pack('<I', n)
        audio = b'data' + struct.pack('<I', 16) + bytes(16)
        wav = b'RIFF' + struct.pack('<I', len(body) + n + len(audio)) + body
        yield f'WAV, a list of {n} bytes', 'a.wav', b''.join((wav, info.ljust(n, b'\0'), audio)), ('Song' if n == 30 << 20 else '', '')
    for n in 14, 1:  # a stream header, and one whose size is under its own 3 bytes
        yield f'Musepack, a first packet of {n} bytes', 'a.mpc', b'MPCKSH' + bytes([n]) + bytes(4) + b'\x08\x80\0\x80\0\x33\x10' + b'RG\x0c\1' + bytes(65 << 20) + ape(), ('Ape song', '')
    song, art = (10, b'TITLE=Song'), (10, b'ARTIST=Art')
    yield 'FLAC', 'a.flac', flac(song, art), ('Song', 'Art')
    for n in 1, 257, 258: yield f'Opus, a comment of {n} pages', 'a.opus', opus(n), ('Song', 'Art') if n < 258 else None  # the 258th starts over 16 MB into the file
    yield 'FLAC, a first block of 16 MB', 'a.flac', flac(song, art, first=0xffffff), None
    yield 'FLAC, a length that wraps', 'a.flac', flac(song, art, (0xfffffffc, b'TITLE=Again')), ('Song', 'Art')
    # the vendor's length, then the count: of 5 to 7 bytes, the count is cut short, or read from a length that wraps
    comment = lambda block: flac()[:42] + struct.pack('>I', 0x84 << 24 | len(block)) + block  # after flac()'s STREAMINFO
    for name, block in (('5 bytes', b'\0\0\0\0\xff'), ('7 bytes', b'\0\0\0\0\xff\xff\xff'), ('7 bytes, a length that wraps', b'\xfe\xff\xff\xff\xff\x3f\0'),
                        ('8 bytes', bytes(8)), ('8 bytes, a count of fields', bytes(4) + b'\1\0\0\0'), ('a negative count', bytes(4) + b'\xff' * 4 + bytes(40))):
        yield f'FLAC, a comment of {name}', 'a.flac', comment(block), ('', '')
    yield 'MP4', 'a.m4a', m4a(lambda data: data(b'Song') + data(b'')), ('Song, ', 'Art')
    yield 'MP4, a data atom of 12 bytes', 'a.m4a', m4a(lambda data: data(b'Song') + SHORT_ATOM * 2), ('Song, , ', 'Art')
    song, art = text(4, 'TIT2', 'Song'), text(4, 'TPE1', 'Art')  # timed lyrics and event times are left alone, whatever they hold
    for fid, body in ((b'SYLT', b''), (b'SYLT', b'\0eng\2\1\0La\0\0\0\0\1'), (b'SYLT', b'\1eng\2\1' + bytes(6 << 20)),
                      (b'ETCO', b'\2'), (b'ETCO', b'\2\3\0\0\0\1'), (b'ETCO', b'\2' + bytes(15 << 20))):
        yield f'{fid.decode()} of {len(body)} bytes', 'a.mp3', tag(4, [song, frame(4, fid, body), art]) + AUDIO, ('Song', 'Art')


def count_cases():
    """As length_cases: each kind of part as often as patch_counts lets it be, the song's name last, then once more."""
    song = text(4, 'TIT2', 'Song')
    for n in 16384, 16385:
        yield f'{n} ID3v2 frames', 'a.mp3', tag(4, [song, frame(4, b'WCOM', b'') * (n - 2), text(4, 'TPE1', 'Art')]) + AUDIO, ('Song', 'Art' if n == 16384 else '')
    for n in 4096, 4097:  # the last has the rest, which ends at its first zero
        yield f'{n} values of a text', 'a.mp3', tag(4, [text(4, 'TIT2', '\0'.join(['x'] * n))]) + AUDIO, (' / '.join(['x'] * 4096), '')
    for n in 16384, 16385:
        items = b''.join(struct.pack('<2I', 1, 0) + b'K%05d\0x' % i for i in range(n - 1)) + struct.pack('<2I', 4, 0) + b'Title\0Song'
        yield f'{n} APEv2 items', 'a.mp3', AUDIO + items + b'APETAGEX' + struct.pack('<4I', 2000, len(items) + 32, n, 0) + bytes(8), ('Song' if n == 16384 else '', '')
    items = struct.pack('<2I', 4, 0) + b'Title\0Song' + struct.pack('<2I', 4000, 0) + b'Title\0Long'
    yield 'APEv2 items, the last longer than the tag', 'a.mp3', AUDIO + items + b'APETAGEX' + struct.pack('<4I', 2000, len(items) + 32, 2, 0) + bytes(8), ('Song', '')
    part = lambda name, body: name + struct.pack('<I', len(body)) + body
    for n in 16384, 16385:
        body = b'WAVE' + part(b'fmt ', struct.pack('<HHIIHH', 1, 2, 44100, 176400, 4, 16)) + part(b'data', bytes(16)) + part(b'JUNK', b'') * (n - 3) + part(b'id3 ', tag(4, [song], pad=65))
        yield f'{n} WAV chunks', 'a.wav', part(b'RIFF', body), ('Song' if n == 16384 else '', '')
    whole, block = flac((10, b'TITLE=Song'), (10, b'ARTIST=Art')), struct.pack('>I', 3 << 24)  # an empty seek table
    for n in 4096, 4097:
        yield f'{n} FLAC blocks', 'a.flac', whole[:42] + block * (n - 2) + whole[42:], ('Song', 'Art') if n == 4096 else None
    yield 'FLAC blocks behind an ID3v2 tag', 'a.flac', tag(4, [song]) + whole, ('Song', 'Art')
    for n in 1024, 1025:
        packets = [b'\x7fFLAC\1\0' + struct.pack('>H', n - 1) + b'fLaC' + whole[4:42], *[block] * (n - 2), whole[42:], bytes(8)]
        pages = [packets[:1], *(packets[i:i+100] for i in range(1, n - 1, 100)), packets[n-1:]]
        data = b''
        for i, page in enumerate(pages):
            laces = b''.join(b'\xff' * (len(p) // 255) + bytes([len(p) % 255]) for p in page)
            data += b'OggS\0' + bytes([2 if not i else 4 if page is pages[-1] else 0]) + bytes(8) + struct.pack('<3IB', 1, i, 0, len(laces)) + laces + b''.join(page)
        yield f'{n} Ogg FLAC blocks', 'a.oga', data, ('Song', 'Art') if n == 1024 else None
    for n in 65535, 65536 + 11:  # 11 are m4a's own, seven of them after these
        yield f'{n} MP4 atoms', 'a.m4a', m4a(lambda data: data(b'Song'), (struct.pack('>I', 8) + b'free') * (n - 11)), ('Song', 'Art') if n == 65535 else None
    wav = lambda *fields: part(b'RIFF', b'WAVE' + part(b'fmt ', struct.pack('<HHIIHH', 1, 2, 44100, 176400, 4, 16)) + part(b'LIST', b'INFO' + b''.join(fields)) + part(b'data', bytes(16)))
    other = lambda n: [part(b'%04d' % i, b'') for i in range(n)]
    for n in 4096, 4097:  # the last one has the artist, or the end of the title
        yield f'{n} fields in a WAV list', 'a.wav', wav(part(b'INAM', b'Song'), *other(n - 2), part(b'IART', b'Art\0')), ('Song', 'Art' if n == 4096 else '')
        yield f'{n} data atoms in an MP4 item', 'a.m4a', m4a(lambda data: data(b'Song') + data(b'') * (n - 2) + data(b'End')), ('Song' + ', ' * 4095 + 'End' * (n == 4096), 'Art')
    yield 'a WAV list with a field twice', 'a.wav', wav(part(b'INAM', b'Old\0'), *other(4), part(b'INAM', b'Song'), part(b'IART', b'Art\0')), ('Song', 'Art')
    picture = lambda body: struct.pack('>I4s2I', 16 + len(body), b'data', 13, 0) + body
    for n in 2, 4096, 4097:
        yield f'{n} pictures in an MP4 cover', 'a.m4a', m4a(lambda data: data(b'Song'), cover=picture(b'') * (n - 1) + picture(b'End')), ('Song', 'Art', '', b'End' * (n < 4097))


def unpack(image, root):
    """The image's lib and usr/lib: the dynamic loader, libc and the TagLib libraries as the device has them."""
    subprocess.run(['unsquashfs', '-no-progress', '-d', str(root), '-f', str(image), 'lib', 'usr/lib'], check=True,
                   stdout=subprocess.DEVNULL)


def driver(build, root, work):
    """The driver, compiled and linked as the device's programs are, against the image's libtag_c and libc."""
    flags = [f for f in FLAGS if f not in ('-mno-abicalls', '-G0')] + ['-mnan=2008', '-mabs=2008', '-mabicalls']
    (work/'driver.c').write_text(DRIVER)
    subprocess.run(['clang', *flags, '-c', str(work/'driver.c'), '-o', str(work/'driver.o')], check=True)
    libs = [root/'usr/lib/libtag_c.so.2.0.1', root/'lib/libc-2.28.so']
    subprocess.run(['ld.lld', '-m', 'elf32ltsmip', '-e', '__start', '--image-base=0x400000', '--allow-shlib-undefined', '--dynamic-linker',
                    '/lib/ld-linux-mipsn8.so.1', str(work/'driver.o'), str(build/'start.o'), *map(str, libs),
                    '-o', str(work/'driver')], check=True)
    return work/'driver'


def read(exe, root, work, data, tail=b'', name=None, genre=False, art=False):
    """The title, artist, album and cover bytes the driver reads from one file, data before its frame and tail after it,
    or data alone as name, or its genre alone, or the kind and bytes of its cover as demo gets them; None when its output is short, 'no end' when it is still reading after 20 s, or how
    it crashed."""
    mmc = work/'mmc'
    mmc.mkdir(exist_ok=True)
    (mmc/(name or 'a.mp3')).write_bytes(data if name else data + AUDIO + tail)
    log, mem, made = work/'out.log', work/'meminfo', work/'tmp/.tmp_picture'
    made.parent.mkdir(exist_ok=True), made.unlink(missing_ok=True)
    mem.write_text('MemTotal:         118000 kB\nMemFree:           20480 kB\n')  # Shanling's FLAC reader asks for it
    e = Emu(exe, root, work, log=log, fsmap={'/mnt/mmc': str(mmc), '/proc/meminfo': str(mem), '/tmp': str(made.parent)},
            argv=('driver', f'/mnt/mmc/{name or "a.mp3"}', *['art'] * art),
            env=('LC_ALL=C', 'GLIBC_TUNABLES=glibc.malloc.perturb=90:glibc.malloc.tcache_count=0'))  # no memory is 0 by chance
    e.quantum = 10**8  # one thread: a stop inside a lock left it waiting for itself
    try:
        e.until(lambda: e.exited is not None, 20)
    except RuntimeError as crash:
        return str(crash)
    finally:
        e.out.close()
    if e.exited is None: return 'no end'
    lines = log.read_bytes().decode('utf-8', 'replace').split('\n')
    if art: return int(lines[0]), made.read_bytes() if made.exists() else b''
    if len(lines) < 6: return None
    try:
        title, artist, album, cover, kind = (bytes.fromhex(x) for x in lines[:5])
    except ValueError:
        return None
    if genre: return kind.decode('utf-8', 'replace')
    return title.decode('utf-8', 'replace'), artist.decode('utf-8', 'replace'), album.decode('utf-8', 'replace'), cover


MP4_FACTORY_GOT = 0x158a70 - 0x69d8  # where libtag keeps the address of ItemFactory::factory
MP4_NAMES = [27, 72]  # in TagLib's ItemFactory::nameHandlerMap and namePropertyMap


class Tables(Emu):
    """Notes, as the song is opened, how many names each of MP4::ItemFactory's tables holds: an atom's kind, and its property."""
    names = None

    def _mmap(self, addr, length, prot, flags, fd, off):
        at = super()._mmap(addr, length, prot, flags, fd, off)
        if prot & 4 and b'libtag.so' in (self.fds.get(fd) or {}).get('path', b''): self.libtag = at - off
        return at

    def sys_open(self, path, *rest):
        if self.names is None and self.cstr(path).startswith(b'/mnt/mmc/'):
            own = self.r32(self.r32(self.libtag + MP4_FACTORY_GOT) + 4)
            self.names = [self.r32(self.r32(own + 8 * i) + 20) for i in range(2)]
        return super().sys_open(path, *rest)


def mp4_names(exe, root, work):
    """Tables' two numbers for an MP3, so no M4A was read before, or how the driver crashed."""
    mmc = work/'mmc'
    mmc.mkdir(exist_ok=True)
    (mmc/'a.mp3').write_bytes(AUDIO)
    e = Tables(exe, root, work, log=work/'out.log', fsmap={'/mnt/mmc': str(mmc)}, argv=('driver', '/mnt/mmc/a.mp3'))
    e.quantum = 10**8  # as in read
    try:
        e.until(lambda: e.exited is not None, 20)
    except RuntimeError as crash:
        return str(crash)
    finally:
        e.out.close()
    if e.exited is None: return 'no end'
    if e.exited: return f'driver exit {e.exited}'
    return e.names


def main():
    if BUILD is None:
        print(__doc__); return 2
    cs = list(cases())
    with tempfile.TemporaryDirectory(prefix='q2-taglib-') as scratch:
        work = pathlib.Path(scratch)
        root = work/'root'
        unpack(BUILD/('stock.squashfs' if STOCK else 'rootfs.squashfs'), root)
        exe = driver(BUILD, root, work)
        names = mp4_names(exe, root, work)  # demo's threads share the tables: they are full as the library has loaded
        failures = int(names != MP4_NAMES)
        if failures: print(f'FAIL MP4 tables: {names} names, want {MP4_NAMES}')
        for name, data, want in cs:
            got = read(exe, root, work, data)
            if got != (want['title'], want['artist'], want['album'], want['cover']):
                failures += 1
                shown = got[:3] + (len(got[3]),) if isinstance(got, tuple) else got
                print(f'FAIL {name}: read {shown}, want {(want["title"], want["artist"], want["album"], len(want["cover"]))}')
        for name, data, want in genres():
            cs.append(name)
            got = read(exe, root, work, data, genre=True)
            if got != want:
                failures += 1
                print(f'FAIL {name}: read {got and got[:60]!r}, want {want[:60]!r}')
        artist = tag(4, [text(4, 'TPE1', 'Art')])  # the file's ID3v2 tag still reads
        for name, tail, title in ape_cases():
            cs.append(name)
            got = read(exe, root, work, artist, tail)
            if got != (title, 'Art', '', b''):
                failures += 1
                print(f'FAIL {name}: read {got and got[:3]}, want {(title, "Art", "")}')
        for name, file, data, want in art_cases():
            cs.append(name)
            got = read(exe, root, work, data, name=file, art=True)
            if got != want:
                failures += 1
                print(f'FAIL {name}: {got if isinstance(got, str) else (got[0], len(got[1]))}, want {(want[0], len(want[1]))}')
        for name, file, data, want in itertools.chain(length_cases(), count_cases()):
            cs.append(name)
            got = read(exe, root, work, data, name=file)
            if got != (want and (*want, '', b'')[:4]):
                failures += 1
                print(f'FAIL {name}: read {got}, want {want}')
    print('stock' if STOCK else 'patched', 'failures', failures, 'of', len(cs) + 1)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
