#!/usr/bin/env python3
"""The DLNA library's readers of what a phone or computer on the network sends, run by test/hci_emu.py's Emu: a small MIPS program
gives each case to the build's libdmr with the real ld.so, libc and libstdc++ of the same image. The image is the build's rootfs.squashfs,
whose library carries tools/build.py's patch_dlna; --stock reads stock.squashfs instead, each case alone, and must fail.
Usage: test/dlna_library.py BUILD_DIR [--stock]"""
import json, pathlib, re, struct, subprocess, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]/'tools'))
from build import DLNA, FLAGS
from hci_emu import Emu
from taglib_id3 import unpack

ARGS = [a for a in sys.argv[1:] if a != '--stock']
BUILD = pathlib.Path(ARGS[0]) if ARGS else None
STOCK = '--stock' in sys.argv
# The library exports only parseDmrMetaData of these: the rest are found by their place from it. A case is a letter, a length
# and its text; each answer is a line of hex fields, as the library writes to the same output.
DRIVER = r'''
int printf(const char *, ...); int sprintf(char *, const char *, ...); int fflush(void *); void *malloc(unsigned); int open(const char *, int, ...); int read(int, void *, unsigned);
int parseDmrMetaData(int, const char *, char *, char *, char *, char *, char *, char *);
struct str { char *p; unsigned n; char s[16]; };  // libstdc++'s std::string
struct track { struct str text[9]; int hq, sq; };
#define GUARD 64
#define FN(at, ret, ...) ((ret (*)(__VA_ARGS__))(base + at))
static struct { unsigned char *p; unsigned n; } made[256];
static unsigned count;
static void *guarded(unsigned n) {  // cJSON's malloc, with bytes after the block that nothing may write
    unsigned char *p = malloc(n + GUARD);
    for (unsigned i = 0; i < n + GUARD; i++) p[i] = 0xa5;
    if (count < 256) made[count].p = p, made[count++].n = n;
    return p;
}
static void kept(void *p) { (void)p; }  // cJSON's free: a freed block's guard would be written by its next user
static int whole(void) {
    for (unsigned i = 0; i < count; i++)
        for (unsigned k = 0; k < GUARD; k++)
            if (made[i].p[made[i].n + k] != 0xa5) return 0;
    return 1;
}
static void number(int n) { printf(",%d", n); }
static void hex(const char *s, unsigned n) {
    printf(",");
    for (unsigned i = 0; i < n; i++) printf("%02x", (unsigned char)s[i]);
}
static void text(const char *s) {
    unsigned n = 0;
    while (s[n]) n++;
    hex(s, n);
}
static struct str string(char *p, unsigned n);
static int now = 1000000;
int time(int *t) { return t ? *t = now : now; }
static char *asked[6], granted[64];  // a SUBSCRIBE's headers, and the time the answer gives it
static int subscribing(void *connection, int kind, int (*each)(void *, int, char *, char *), void *request) {
    static char *names[] = { "HOST", "NT", "CALLBACK", "TIMEOUT", "SID" };
    if (kind == 1) for (int i = 0; i < 5; i++) if (asked[i]) each(request, kind, names[i], asked[i]);
    return 1;
}
static int answered(void *response, const char *name, const char *value) {
    if (name[0] == 'T' && name[1] == 'I') for (int i = 0; i < 63 && (granted[i] = value[i]); i++);
    return 1;
}
static int none(void) { return 0; }
static void *subscriber(void) {  // 192.0.2.9
    static unsigned char address[128] = { 2, 0, 0, 0, 192, 0, 2, 9 };
    static void *at = address;
    return &at;
}
// A SUBSCRIBE to a service of the Q2's: how it is answered. Its reader is given the request as answer_to_connection made it.
static int subscribe(char *base, char *path, char *time, char *sid) {
    unsigned no = 0;
    void *transaction = 0;
    asked[0] = "192.0.2.7:49152", asked[1] = sid ? 0 : "upnp:event", asked[2] = sid ? 0 : "<http://192.0.2.9:49152/cb>", asked[3] = time, asked[4] = sid;
    granted[0] = 0;
    FN(0x15279c, int, void *, void *, char *, char *, char *, char *, unsigned *, void **)(0, 0, path, "SUBSCRIBE", "HTTP/1.1", 0, &no, &transaction);
    FN((sid ? 0x1826a4 : 0x180784), void, void *)(transaction);
    return ((int *)transaction)[0x104 / 4];
}
static char says[96];  // how many subscriptions the first service has then, and the time the last was given
// Subscriptions of 1,800 s, the seconds after them, more of 300 s, seconds again, then one with the TIMEOUT that follows: how that one is answered
static int subscriptions(char *base, char *p) {
    int *before = (int *)p, renew = before[4];
    unsigned device[0x300 / 4] = { 1, (unsigned)none }, *service[2], *list = device + 0x278 / 4;
    unsigned char address[2][0x84] = { { 1, 0, 0, 0, 2, 0, 0, 0, 192, 0, 2, 7 }, { 1, 0, 0, 0, 2, 0, 0, 0, 255, 255, 255, 0 } };
    void *addresses[2] = { address[0], address[1] }, *face[0x80 / 4] = { 0 }, *faces[1] = { face };
    face[0x50 / 4] = addresses, face[0x54 / 4] = face[0x58 / 4] = addresses + 1, face[0x5c / 4] = addresses + 1, face[0x60 / 4] = face[0x64 / 4] = addresses + 2;
    ((void **)(base + 0x2bef2c))[0] = faces, ((void **)(base + 0x2bef2c))[1] = ((void **)(base + 0x2bef2c))[2] = faces + 1;  // the Q2's own network, 192.0.2.7/24
    *(struct str *)(device + 0x174 / 4) = string("Q2", 2), device[0x284 / 4] = device[0x288 / 4] = -1, list[2] = 2;
    for (int i = 0; i < 2; i++) {  // its services: std::list nodes
        unsigned *node = service[i] = malloc(0x100);
        for (int k = 0; k < 64; k++) node[k] = 0;
        for (int k = 0; k < 6; k++) *(struct str *)(node + 2 + 6 * k) = string(i ? "/b" : "/a", 2);
        node[0x98 / 4] = 1, node[0xa0 / 4] = node[0xa4 / 4] = (unsigned)(node + 0xa0 / 4);
    }
    list[0] = list[1] = (unsigned)service[0], service[0][0] = service[0][1] = (unsigned)service[1], service[1][0] = service[1][1] = (unsigned)list;
    list[1] = (unsigned)service[1], service[0][1] = (unsigned)list, service[1][1] = (unsigned)service[0];
    *(void **)(base + 0x2befb4) = device, *(void **)(base + 0x2b997c) = subscribing, *(void **)(base + 0x2b9980) = subscriber, *(void **)(base + 0x2b998c) = answered;
    int refused = 0;
    for (int half = 0; half < 2; half++) {
        for (int k = 0; k < before[2 * half]; k++) {
            refused += subscribe(base, "/a", half ? "Second-300" : "Second-1800", 0) != 200;
            ((unsigned *)service[0][0xa4 / 4])[0x28 / 4] = 1;  // as its first event leaves it
        }
        now += before[2 * half + 1];
    }
    char *sid = 0, *time = p[20] ? p + 20 : 0;
    if (renew) {  // the last one made, by the name it was given
        unsigned *last = (unsigned *)service[0][0xa4 / 4];
        sid = *(char **)((char *)last + 8);
    }
    int status = subscribe(base, renew == 2 ? "/b" : "/a", time, renew == 1 ? sid : 0);
    *(void **)(base + 0x2befb4) = 0;
    for (int i = 0; i < 3; i++) ((void **)(base + 0x2bef2c))[i] = 0;
    sprintf(says, "%u, %s", service[0][0x9c / 4], refused ? "refused before" : granted);
    return status;
}
static struct str string(char *p, unsigned n) { return (struct str){ p, n, { 0 } }; }
int main(int argc, char **argv) {
    char *base = (char *)parseDmrMetaData - 0xfab04, out[6][1024];
    unsigned head[2];  // the case's letter, and its length
    int fd = open(argv[1], 0);
    char up = 1, *upnp = &up;
    if (base[0] != 0x7f || base[1] != 'E') return 3;
    *(void **)(base + 0x2b8e90) = guarded, *(void **)(base + 0x2b8e94) = kept;
    *(void **)(base + 0x2beed0) = &upnp;  // libupnpp's own object, which demo makes at start: here only its word that it is up
    while (read(fd, head, 8) == 8) {
        unsigned n = head[1];
        char *p = malloc(n + 1);
        for (unsigned k = 0; k < n;) k += read(fd, p + k, n - k);
        p[n] = 0;
        if (head[0] == 'G') {
            printf("\n=G,%d", subscriptions(base, p)), text(says), printf(";\n"), fflush(0);
            continue;
        }
        struct str s = string(p, n);
        count = 0;
        printf("\n=%c", head[0]);
        if (head[0] == 'J') {  // cJSON_Parse
            void **item = FN(0xecf44, void **, char *)(p);
            number(item != 0), number(whole());
            if (item) text(item[4] ? item[4] : "none");
        } else if (head[0] == 'T') {  // a QPlay track list
            struct track *list[3] = { 0 };  // a std::vector
            void *parser[2] = { &s, list };
            number(FN(0xf0e08, int, void *, int)(parser, 0));
            number(whole());
            for (struct track *t = list[0]; t < list[1]; t++)
                for (int i = 1; i < 9; i++) hex(t->text[i].p, t->text[i].n);
        } else if (head[0] == 'I') {  // std::stoi
            number(FN(0xa1ff0, int, struct str *, unsigned *, int)(&s, 0, 10));
        } else if (head[0] == 'Q') {  // queryvalues_cb: the text is KEY or KEY=VALUE, the pairs a std::map
            unsigned request[0x100 / 4] = { 0 }, *map = request + 0xd4 / 4;
            char *value = 0;
            for (unsigned i = 0; i < n; i++)
                if (p[i] == '=' && !value) p[i] = 0, value = p + i + 1;
            map[2] = map[3] = (unsigned)map;
            number(FN(0x154318, int, void *, int, char *, char *)(request, 8, p, value));
            number(map[4]);
            if (map[4]) text(*(char **)(map[2] + 0x10)), text(*(char **)(map[2] + 0x28));
        } else if (head[0] == 'B') {  // answer_to_connection: a part of a request's body after what came before it
            unsigned have = ((unsigned *)p)[0], add = ((unsigned *)p)[1], request[0x200 / 4] = { 0 };
            void *transaction = request;
            struct str *body = (struct str *)(request + 0xe8 / 4);
            *body = string(malloc(have + 1), have);
            *(unsigned *)body->s = have;
            number(FN(0x15279c, int, void *, void *, char *, char *, char *, char *, unsigned *, void **)(0, 0, 0, 0, 0, malloc(add), &add, &transaction));
            number(body->n - have), number(add);
        } else {  // '0' a song's metadata, '1' an entry of a playlist's
            for (int i = 0; i < 6; i++) out[i][0] = 0;
            number(parseDmrMetaData(head[0] - '0', p, out[0], out[1], out[2], out[3], out[4], out[5]));
            for (int i = 0; i < 6; i++) text(out[i]);
        }
        printf(";\n");
        fflush(0);
    }
    return 0;
}
'''
FIELDS = 'trackURIs', 'title', 'creator', 'album', 'albumArtURI', 'songID', 'duration', 'protocolInfo'  # a track's, in the library's order


def didl(inside): return ('<?xml version="1.0" encoding="utf-8"?><DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                          'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">' + inside + '</DIDL-Lite>')


TAGS = ('<dc:title>Lied &amp; Sång 歌</dc:title><upnp:artist>Künstler</upnp:artist><upnp:album>Album</upnp:album>'
        '<upnp:albumArtURI>http://192.0.2.1/a.jpg</upnp:albumArtURI><upnp:class>object.item.audioItem.musicTrack</upnp:class>')
RES = '<res protocolInfo="http-get:*:audio/flac:*" duration="0:03:20">http://192.0.2.1/a.flac</res>'


def cases():
    """(name, letter, text, the answer's fields)."""
    J = lambda name, text, want: (f'JSON, {name}', 'J', b'"' + text.encode() + b'"', ('1', '1', want))
    yield J('plain text', r'Sång 歌 \"a\" \\ \/ \n\t', 'Sång 歌 "a" \\ / \n\t')
    yield J('escapes', r'\u00e9\u6B4C\ud83d\ude00\uFB01x', 'é歌😀ﬁx')
    yield J('null in text', r'Hi\u0000There', 'HiThere')
    yield J('null after half a pair', r'a\ud83d\u0000b', 'ab')
    for digits in ('', '0', '00', '000'):
        yield J(f'{len(digits)} digits', r'x\u' + digits, 'x' + digits)
    yield J('half a pair', r'a\ud83dx\ude00y', 'axy')
    yield J('half a pair, then another escape', r'a\ud83d\u0041b', 'ab')
    yield J('an escape of no digits', r'a\uZZZZb', 'aZZZZb')
    yield J('an escape cut short', r'a\u12"' + 'b' * 5000, 'a12')
    yield J('an escape at the end', r'\u"' + 'b' * 5000, '')
    yield J('half a pair, then an escape at the end', r'\ud83d\u"' + 'b' * 5000, '')
    yield 'JSON, a backslash last', 'J', b'"abc\\', ('0', '1')
    yield 'body of the most', 'B', struct.pack('<2I', 2047990, 10), ('1', '10', '0')
    yield 'body a byte over', 'B', struct.pack('<2I', 2047990, 11), ('0', '0', '11')
    yield 'body, first part', 'B', struct.pack('<2I', 0, 100), ('1', '100', '0')
    yield 'query', 'Q', b'a=b c', ('1', '1', 'a', 'b c')
    yield 'query, an empty value', 'Q', b'a=', ('1', '1', 'a', '')
    yield 'query, no value', 'Q', b'a', ('1', '0')
    for text, n in ('200', 200), ('-1', -1), (' 7x', 7), ('', 0), ('x', 0), ('99999999999', 2**31 - 1): yield f'number {text!r}', 'I', text.encode(), (str(n),)
    song = ('Lied & Sång 歌', 'Künstler', 'Album', 'http://192.0.2.1/a.jpg')
    full, bare, none = didl(f'<item id="1">{TAGS}{RES}</item>'), didl(f'<item id="1">{TAGS}</item>'), ('-1', *[''] * 6)
    G = lambda name, first, wait, more, after, time, *want, what=0: (f'subscription, {name}', 'G', struct.pack('<5i', first, wait, more, after, what) + time.encode(), want)
    yield G('the 64th', 63, 0, 0, 0, 'Second-1800', '200', '64, Second-1800')
    yield G('the 65th', 64, 0, 0, 0, 'Second-1800', '500', '64, ')
    yield G('the first of another service', 64, 0, 0, 0, 'Second-1800', '200', '64, Second-1800', what=2)
    yield G('64 whose time is over', 64, 1801, 0, 0, 'Second-1800', '200', '1, Second-1800')
    yield G('32 over, 32 not', 32, 1600, 32, 250, 'Second-1800', '200', '33, Second-1800')
    yield G('32 not over, 32 over', 32, 0, 32, 400, 'Second-1800', '200', '33, Second-1800')
    for time, want in ('infinite', 1801), ('Second-infinite', 1801), ('Second--5', 1801), ('Second-7200', 1801), ('Second-2147483647', 1801), ('', 1801), ('Second-300', 300), ('Second-1801', 1801):
        yield G(f'time {time!r}', 0, 0, 0, 0, time, '200', f'1, Second-{want}')
        yield G(f'renewed for {time!r}', 1, 0, 0, 0, time, '200', f'1, Second-{want}', what=1)
    for kind in '01':
        yield f'metadata {kind}', kind, full.encode(), ('1', *song, *(('', '') if kind == '0' else ('', '0:03:20')))
        yield f'metadata {kind}, no res', kind, bare.encode(), ('1', *song, '', '')
        yield f'metadata {kind}, empty', kind, didl('').encode(), none
        yield f'metadata {kind}, a container alone', kind, didl('<container id="1"><dc:title>x</dc:title></container>').encode(), none
        yield f'metadata {kind}, a DOCTYPE', kind, full.replace('?>', '?><!DOCTYPE a [<!ENTITY b "x">]>', 1).encode(), none
    track = {k: f'{k} é' for k in FIELDS} | {'trackURIs': ['http://192.0.2.1/a.flac', 'http://192.0.2.1/b.flac'], 'HQ': 1}
    texts = lambda t: tuple(v[0] if isinstance(v := t.get(k, ''), list) else v if isinstance(v, str) else '' for k in FIELDS)
    T = lambda name, *tracks: (f'tracks, {name}', 'T', json.dumps({'TracksMetaData': list(tracks)}).encode(), ('1', '1', *[x for t in tracks for x in texts(t)]))
    yield T('two', track, track | {'title': '歌'})
    yield T('none')
    for k in FIELDS:
        yield T(f'no {k}', {a: v for a, v in track.items() if a != k}, track)
        for wrong in ([5],) if k == 'trackURIs' else (5, None, {}):
            name, letter, text, want = T(f'{k} as {json.dumps(wrong)}', track | {k: wrong}, track)
            yield name, letter, text, ('1', '1', *texts({**track, k: ''}), *texts(track))


def driver(build, root, work):
    """The driver, compiled and linked as the device's programs are, against the image's library and libc. The library takes
    its actions (dmrActionPlay and so on) and zlib from demo: here the actions do nothing."""
    symbols = subprocess.check_output(['readelf', '--dyn-syms', '-W', str(root/DLNA)], text=True)
    actions = ''.join(f'void {name}(void) {{}}\n' for name in re.findall(r' UND (dmrAct\w+)', symbols))
    flags = [f for f in FLAGS if f not in ('-mno-abicalls', '-G0')] + ['-mnan=2008', '-mabs=2008', '-mabicalls', '-fPIC']  # parseDmrMetaData's address in the library, not a stub's
    (work/'driver.c').write_text(actions + DRIVER)
    subprocess.run(['clang', *flags, '-c', str(work/'driver.c'), '-o', str(work/'driver.o')], check=True)
    subprocess.run(['ld.lld', '-m', 'elf32ltsmip', '-e', '__start', '--image-base=0x400000', '--allow-shlib-undefined', '--dynamic-linker',
                    '/lib/ld-linux-mipsn8.so.1', str(work/'driver.o'), str(build/'start.o'), '-L', str(root/'usr/lib'), '-ldmr', '-l:libz.so.1', str(root/'lib/libc-2.28.so'),
                    '-o', str(work/'driver')], check=True)
    return work/'driver'


def answers(exe, root, work, cs):
    """The fields of each case's answer in order, up to one that ends the program; and how it ended, None as it should."""
    (work/'cases').write_bytes(b''.join(struct.pack('<2I', ord(kind), len(text)) + text for _, kind, text, _ in cs))
    log = work/'out.log'
    e = Emu(exe, root, work, log=log, fsmap={'/tmp/cases': str(work/'cases')}, argv=('driver', '/tmp/cases'), env=('LC_ALL=C',))
    end = None
    try:
        e.until(lambda: e.exited is not None, 60)
        if e.exited: end = f'exit {e.exited}'
    except RuntimeError as crash:
        end = str(crash)
    finally:
        e.out.close()
    if e.exited is None and end is None: end = 'no end'
    return re.findall(r'\n=(.)((?:,[-0-9a-f]*)*);', log.read_text(errors='replace')), end


def shown(kind, fields):
    """An answer's fields, its text from hex."""
    numbers = {'J': 2, 'T': 2, 'Q': 2, 'B': 3}.get(kind, 1)
    return *fields[:numbers], *[bytes.fromhex(f).decode('utf-8', 'replace') for f in fields[numbers:]]


def main():
    if BUILD is None:
        print(__doc__); return 2
    cs, failures = list(cases()), 0
    with tempfile.TemporaryDirectory(prefix='q2-dlna-') as scratch:
        work = pathlib.Path(scratch)
        root = work/'root'
        unpack(BUILD/('stock.squashfs' if STOCK else 'rootfs.squashfs'), root)
        exe = driver(BUILD, root, work)
        for some in [[c] for c in cs] if STOCK else [cs]:
            got, end = answers(exe, root, work, some)
            for i, (name, kind, _, want) in enumerate(some):
                have = shown(kind, got[i][1].split(',')[1:]) if i < len(got) else end
                if have != want:
                    failures += 1
                    print(f'FAIL {name}: {have}, want {want}')
    print('stock' if STOCK else 'patched', 'failures', failures, 'of', len(cs))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
