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
static int threads, *server;
static long long full[40];  // a jmp_buf
static void *(*listener)(void *), *listens;
int _setjmp(long long *) __attribute__((returns_twice)); void longjmp(long long *, int) __attribute__((noreturn));
int pipe2(int *ends, int flags) { return ends[0] = 600, ends[1] = 601, 0; }
int bind(void) { return 0; }
static int thread(void *id, void *attributes, void *(*run)(void *), void *with) {  // the first is the one that listens; none runs
    if (!threads++) listener = run, listens = with;
    return 0;
}
int accept4(int fd, unsigned char *from, unsigned *size, int flags) {  // from 192.0.2.9
    for (int i = 0; i < 16; i++) from[i] = i == 0 ? 2 : i == 4 ? 192 : i == 6 ? 2 : i == 7 ? 9 : 0;
    return *size = 16, 500;
}
int select(int top, unsigned *in, unsigned *out, unsigned *odd, void *time) {  // a client is always there
    int fd = server[0x90 / 4];
    if (!(in[fd / 32] >> fd % 32 & 1)) longjmp(full, 1);  // the server no longer asks for one
    for (int i = 0; i < 32; i++) in[i] = 0;
    in[fd / 32] = 1u << fd % 32;
    return 1;
}
#define GUARD 64
#define FN(at, ret, ...) ((ret (*)(__VA_ARGS__))(base + at))
static struct { unsigned char *p; unsigned n; } made[256];
static unsigned count;
static int live;  // blocks cJSON has not freed
static void *guarded(unsigned n) {  // cJSON's malloc, with bytes after the block that nothing may write
    unsigned char *p = malloc(8 + n + GUARD) + 8;
    ((unsigned *)p)[-2] = GUARD;  // not freed yet
    for (unsigned i = 0; i < n + GUARD; i++) p[i] = 0xa5;
    if (count < 256) made[count].p = p, made[count++].n = n;
    live++;
    return p;
}
static void kept(void *p) {  // cJSON's free: a freed block's guard would be written by its next user
    if (p && ((unsigned *)p)[-2] == GUARD) ((unsigned *)p)[-2] = 0, live--;
}
static int whole(void) {
    for (unsigned i = 0; i < count; i++)
        for (unsigned k = 0; k < GUARD; k++)
            if (made[i].p[made[i].n + k] != 0xa5) return 0;
    return 1;
}
static int linked(void **item) {  // each of its items knows the one before it, as cJSON's own calls need
    for (void **i = item[2]; i; i = i[0])
        if ((i[0] && ((void **)i[0])[1] != i) || !linked(i)) return 0;
    return 1;
}
static void number(int n) { printf(",%d", n); }
static void hex(const char *s, unsigned n) {
    printf(",");
    for (unsigned i = 0; i < n; i++) printf("%02x", (unsigned char)s[i]);
}
static long long waits;  // how long a search's answer waits, in ms: 0 when it goes out at once, -1 when there is none
int rand(void) { return 2147482899; }
static int later(void *timer, int kind, long long ms) { return waits = ms, 0; }
static int at_once(void) { return waits = 0; }
static void text(const char *s) {
    unsigned n = 0;
    while (s[n]) n++;
    hex(s, n);
}
static struct str string(char *p, unsigned n);
static int now = 1000000;
int time(int *t) { return t ? *t = now : now; }
static char *asked[5], granted[64], *events;  // a SUBSCRIBE's headers, the time the answer gives it, and where its events go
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
    asked[0] = "192.0.2.7:49152", asked[1] = sid ? 0 : "upnp:event", asked[2] = sid ? 0 : events, asked[3] = time, asked[4] = sid;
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
    *(struct str *)(device + 0x174 / 4) = string("Q2", 2), device[0x284 / 4] = device[0x288 / 4] = -1, list[2] = 2;
    for (int i = 0; i < 2; i++) {  // its services: std::list nodes
        unsigned *node = service[i] = malloc(0x100);
        for (int k = 0; k < 64; k++) node[k] = 0;
        for (int k = 0; k < 6; k++) *(struct str *)(node + 2 + 6 * k) = string(i ? "/b" : "/a", 2);
        node[0x98 / 4] = 1, node[0xa0 / 4] = node[0xa4 / 4] = (unsigned)(node + 0xa0 / 4);
    }
    list[0] = (unsigned)service[0], service[0][0] = (unsigned)service[1], service[1][0] = (unsigned)list;
    list[1] = (unsigned)service[1], service[0][1] = (unsigned)list, service[1][1] = (unsigned)service[0];
    *(void **)(base + 0x2befb4) = device, *(void **)(base + 0x2b997c) = subscribing, *(void **)(base + 0x2b9980) = subscriber, *(void **)(base + 0x2b998c) = answered;
    int refused = 0;
    events = renew == 3 ? "<http://player.example:49152/cb>" : "<http://192.0.2.9:49152/cb>";
    for (int half = 0; half < 2; half++) {
        for (int k = 0; k < before[2 * half]; k++) {
            refused += subscribe(base, "/a", half ? "Second-300" : "Second-1800", 0) != 200;
            ((unsigned *)service[0][0xa4 / 4])[0x28 / 4] = 1;  // as its first event leaves it
        }
        now += before[2 * half + 1];
    }
    char *sid = 0, *time = p[20] ? p + 20 : 0;
    if (renew == 1) {  // the last one made, by the name it was given
        unsigned *last = (unsigned *)service[0][0xa4 / 4];
        sid = *(char **)((char *)last + 8);
    }
    int status = subscribe(base, renew == 2 ? "/b" : "/a", time, sid);
    *(void **)(base + 0x2befb4) = 0;
    sprintf(says, "%u, %s", service[0][0x9c / 4], refused ? "refused before" : granted);
    return status;
}
static struct str string(char *p, unsigned n) { return (struct str){ p, n, { 0 } }; }
static int looked;
int strcmp(const char *, const char *);
int getaddrinfo(const char *name, const char *service, const void *hints, void **result) {
    static unsigned char local[16] = { 2, 0, 0, 0, 192, 0, 2, 7 };  // sockaddr_in
    static unsigned info[8] = { 0, 2, 1, 6, 16, (unsigned)local, 0, 0 };  // addrinfo
    looked = 1;
    if (strcmp(name, "player.example")) return -2;  // EAI_NONAME
    *result = info;
    looked = 2;
    return 0;
}
void freeaddrinfo(void *result) {}
static char *host;
// libmicrohttpd's MHD_get_connection_values and MHD_get_connection_info, for a request with one header from an IPv4 address
static int headers(void *connection, int kind, int (*each)(void *, int, char *, char *), void *request) {
    if (kind == 1) each(request, kind, "HOST", host);
    return 1;
}
static void *client(void) {
    static unsigned short address[64] = { 2 };
    static void *at = address;
    return &at;
}
int main(int argc, char **argv) {
    char *base = (char *)parseDmrMetaData - 0xfab04, out[6][1024];
    unsigned head[2];  // the case's letter, and its length
    int fd = open(argv[1], 0);
    char up = 1, *upnp = &up;
    if (base[0] != 0x7f || base[1] != 'E') return 3;
    *(void **)(base + 0x2b8e90) = guarded, *(void **)(base + 0x2b8e94) = kept;
    *(void **)(base + 0x2beed0) = &upnp;  // libupnpp's own object, which demo makes at start: here only its word that it is up
    // One local interface with both kinds of address. Without an interface even a numeric Host is refused.
    unsigned iface[26] = { 3 }, *one = iface;
    void *ips[2], *masks[2], *interfaces[3] = { &one, &one + 1, &one + 1 };
    FN(0x163aac, void, void *, const char *)(&ips[0], "192.0.2.7");
    FN(0x163aac, void, void *, const char *)(&ips[1], "2001:db8::7");
    FN(0x163aac, void, void *, const char *)(&masks[0], "255.255.255.0");
    FN(0x163aac, void, void *, const char *)(&masks[1], "ffff:ffff:ffff:ffff::");
    iface[20] = (unsigned)ips, iface[21] = iface[22] = (unsigned)(ips + 2);
    iface[23] = (unsigned)masks, iface[24] = iface[25] = (unsigned)(masks + 2);
    *(void **)(base + 0x2b935c) = interfaces;
    while (read(fd, head, 8) == 8) {
        unsigned n = head[1];
        char *p = malloc(n + 1);
        for (unsigned k = 0; k < n;) k += read(fd, p + k, n - k);
        p[n] = 0;
        if (head[0] == 'G') {
            looked = 0;
            int status = subscriptions(base, p);
            printf("\n=G,%d,%d", status, looked), text(says), printf(";\n"), fflush(0);
            continue;
        }
        struct str s = string(p, n);
        count = live = 0;
        printf("\n=%c", head[0]);
        if (head[0] == 'S' || head[0] == 'W') {
            unsigned device[0x300 / 4] = { 1 };
            *(void **)(base + 0x2befb4) = device, *(void **)(base + 0x2bef4c) = base;  // the handle of the Q2's own device, and the timer
            *(void **)(base + 0x2b9344) = later, *(void **)(base + 0x2b934c) = at_once;
            waits = -1;
            if (head[0] == 'S') {  // ssdp_handle_device_request: a search whose MX is the text
                unsigned address[32] = { 2 };
                char *search[25] = { 0 };
                search[0x20 / 4] = "\"ssdp:discover\"", search[0x28 / 4] = p, search[0x48 / 4] = "upnp:rootdevice";
                FN(0x192ce0, void, void *, void *)(search, address);
            } else {  // a complete search packet, including its HOST
                char *packet[0x84 / 4] = { (char *)2 }, *job[2] = { 0, (char *)packet };
                packet[0x80 / 4] = p, looked = 0;
                FN(0x195100, void, void *)(job);
                number(looked);
            }
            *(void **)(base + 0x2befb4) = 0;
            printf(",%lld", waits);
        } else if (head[0] == 'J') {  // cJSON_Parse
            void **item = FN(0xecf44, void **, char *)(p);
            number(item != 0), number(whole() && (!item || linked(item)));
            if (item) text(item[4] ? item[4] : "none");
        } else if (head[0] == 'C') {  // MHD_start_daemon as npupnp's StartMiniServer calls it, then the thread it makes, until it takes no more
            *(void **)(base + 0x2bcd78) = thread;  // its pthread_create
            server = FN(0x1ac860, int *, unsigned, int, void *, void *, void *, void *, ...)(0xd, 49152, 0, 0, base + 0x15279c, 0, 4, base + 0x1525a0, 0, 3, 30, 0);
            if (server && !_setjmp(full)) listener(listens);
            number(threads - 1);
        } else if (head[0] == 'T') {  // a QPlay track list
            struct track *list[3] = { 0 };  // a std::vector
            void *parser[2] = { &s, list };
            number(FN(0xf0e08, int, void *, int)(parser, 0));
            number(whole());
            number(live);
            struct str reply = string(malloc(1 << 16), 0), had = reply;
            *(unsigned *)reply.s = (1 << 16) - 1;  // it has room already, which it keeps
            number(FN(0xf1584, int, void *, void *)(list, &reply));  // the reply that lists them
            number(live + (reply.p != had.p));
            hex(reply.p, reply.n);
            for (struct track *t = list[0]; t < list[1]; t++)
                for (int i = 0; i < 9; i++) hex(t->text[i].p, t->text[i].n);
        } else if (head[0] == 'I') {  // std::stoi
            number(FN(0xa1ff0, int, struct str *, unsigned *, int)(&s, 0, 10));
        } else if (head[0] == 'N') {  // UPnPDirContent::parse of a DIDL-Lite text: the items it holds, -1 for no XML
            unsigned content[16] = { 0 };
            FN(0xaaca4, void, void *)(content);
            int read = FN(0x1100c8, int, void *, struct str *, int)(content, &s, 0);
            number(read ? (int)(content[4] - content[3]) / 172 : -1);
        } else if (head[0] == 'Q') {  // queryvalues_cb: the text is KEY or KEY=VALUE, the pairs a std::map
            unsigned request[0x100 / 4] = { 0 }, *map = request + 0xd4 / 4;
            char *value = 0;
            for (unsigned i = 0; i < n; i++)
                if (p[i] == '=' && !value) p[i] = 0, value = p + i + 1;
            map[2] = map[3] = (unsigned)map;
            number(FN(0x154318, int, void *, int, char *, char *)(request, 8, p, value));
            number(map[4]);
            if (map[4]) text(*(char **)(map[2] + 0x10)), text(*(char **)(map[2] + 0x28));
        } else if (head[0] == 'H') {  // get_req_headers at the end of the headers, the text after them read already: the room left, whether the last argument has a value
            unsigned request[0x200 / 4] = { 0 }, daemon[0x200 / 4] = { 0 }, last[0x40 / 4] = { 0 }, room = ((unsigned *)p)[0];
            char *start = p + 8;
            if (((unsigned *)p)[1]) last[4] = (unsigned)start, last[5] = 1;
            request[0x18 / 4] = (unsigned)daemon, request[0x28 / 4] = request[0x48 / 4] = (unsigned)start, request[0x40 / 4] = (unsigned)last;
            request[0xdc / 4] = (unsigned)start + 32, request[0xf8 / 4] = room, request[0xfc / 4] = n - 40;
            int read = FN(0x1a0068, int, void *, int)(request, 0);
            number(read && request[0x148 / 4] == 4 ? (char *)request[0xdc / 4] - start : -1);  // where the text is, from their start
            hex((char *)request[0xdc / 4], request[0xfc / 4]);
        } else if (head[0] == 'B') {  // answer_to_connection: a part of a request's body after what came before it
            unsigned have = ((unsigned *)p)[0], add = ((unsigned *)p)[1], request[0x200 / 4] = { 0 };
            void *transaction = request;
            struct str *body = (struct str *)(request + 0xe8 / 4);
            *body = string(malloc(have + 1), have);
            *(unsigned *)body->s = have;
            number(FN(0x15279c, int, void *, void *, char *, char *, char *, char *, unsigned *, void **)(0, 0, 0, 0, 0, malloc(add), &add, &transaction));
            number(body->n - have), number(add);
        } else if (head[0] == 'L') {  // answer_to_connection: a request's first call, which reads its Host, and the lookups made for it
            unsigned none = 0;
            void *transaction = 0;
            *(void **)(base + 0x2b997c) = headers, *(void **)(base + 0x2b9980) = client;
            host = p, looked = 0;
            number(FN(0x15279c, int, void *, void *, char *, char *, char *, char *, unsigned *, void **)(0, 0, "/", "POST", "HTTP/1.1", 0, &none, &transaction));
            text(looked == 2 ? "resolved" : looked ? "unknown" : "");
        } else if (head[0] == 'U') {  // parse_uri, for a request's path and the address a controller wants its events at
            unsigned uri[0x134 / 4] = { 0 };
            for (unsigned at = 1; at < 0xb4 / 4; at += at == 7 || at == 38 ? 1 : 6)  // its texts, with a word after the first and the sixth
                if (at != 7 && at != 38) *(struct str *)(uri + at) = string((char *)(uri + at + 2), 0);
            looked = 0;
            int bad = FN(0x16a664, int, struct str *, void *)(&s, uri);
            number(bad ? bad : *(unsigned short *)(uri + 0xb4 / 4));  // the address's family, 0 for a name
            text(looked ? "looked up" : "");
            hex(*(char **)(uri + 0x68 / 4), uri[0x6c / 4]);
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


def subscription(name, first, wait, more, after, time, status, reply, *, what=0, lookup=0):
    data = struct.pack('<5i', first, wait, more, after, what) + time.encode()
    return f'subscription, {name}', 'G', data, (status, str(lookup), reply)


def addresses(stock=False):
    """Only stock asks DNS. A name that resolves locally still gets the same POST refusal, but stock accepts it for events."""
    for host, lookup in (('player.example', 'resolved'), ('player.example:49152', 'resolved'), ('player', 'unknown'), ('', 'unknown'), ('198.51.100.1', '')):
        yield f'Host {host!r}', 'L', host.encode(), ('0', lookup if stock else '')
    for host in '192.0.2.7:49152', '[2001:db8::7]:49152': yield f'Host {host!r}', 'L', host.encode(), ('1', '')
    for uri, family, host in (('http://player.example:49152/cb', 0, 'player.example:49152'), ('//player.example/evt', 0, 'player.example'),
                              ('http://192.0.2.7:49152/cb', 2, '192.0.2.7:49152'), ('http://[2001:db8::7]:49152/cb', 10, '[2001:db8::7]:49152'), ('/evt?a=b', 0, '')):
        resolved = stock and host.startswith('player.example')
        yield f'address {uri}', 'U', uri.encode(), ('2' if resolved else str(family), 'looked up' if resolved else '', host)
    for host, lookup, wait in ('player.example:1900', '2', '-1'), ('239.255.255.250:1900', '0', '99'):
        packet = f'M-SEARCH * HTTP/1.1\r\nHOST: {host}\r\nMAN: "ssdp:discover"\r\nMX: 1\r\nST: upnp:rootdevice\r\n\r\n'
        yield f'search at {host}', 'W', packet.encode(), (lookup if stock else '0', wait)
    yield subscription('events at an address', 0, 0, 0, 0, 'Second-1800', '200', '1, Second-1800')
    yield subscription('events at a name', 0, 0, 0, 0, 'Second-1800', '200' if stock else '412', '1, Second-1800' if stock else '0, ', what=3, lookup=2 if stock else 0)


def cases():
    """(name, letter, text, the answer's fields)."""
    J = lambda name, text, want: (f'JSON, {name}', 'J', b'"' + text.encode() + b'"', ('1', '1', want))
    for mx in '1', '3', '5', '6', '120', '2147483', '2147483647', '-1': yield f'search, MX {mx}', 'S', mx.encode(), ('99',)
    yield 'search, MX 0', 'S', b'0', ('0',)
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
    for opened, closed in ('[', ']'), ('{"a":', '}'), ('[{"a":', '}]'), ('[1,', ']'), ('{"a":1,"b":', '}'):
        n = 16 if closed == '}]' else 32
        yield f'JSON, {opened} to 32 levels', 'J', (opened*n + '1' + closed*n).encode(), ('1', '1', 'none')
        yield f'JSON, {opened} to 33 levels', 'J', ('[' + opened*n + '1' + closed*n + ']').encode(), ('0', '1')
    yield 'JSON, 2000 lists beside one another', 'J', ('[' + ','.join(['[[]]']*2000) + ']').encode(), ('1', '1', 'none')
    yield 'body of the most', 'B', struct.pack('<2I', 2047990, 10), ('1', '10', '0')
    yield 'body a byte over', 'B', struct.pack('<2I', 2047990, 11), ('0', '0', '11')
    yield 'body, first part', 'B', struct.pack('<2I', 0, 100), ('1', '100', '0')
    yield from addresses()
    yield 'query', 'Q', b'a=b c', ('1', '1', 'a', 'b c')
    yield 'query, an empty value', 'Q', b'a=', ('1', '1', 'a', '')
    yield 'query, no value', 'Q', b'a', ('1', '0')
    for value in 1, 0:
        for room in 4000, 1500, 100:
            yield f'headers, {room} bytes left, value {value}', 'H', struct.pack('<2I', room, value) + bytes(32) + b'\r\nabc', ('34', 'abc')
    for text, n in ('200', 200), ('-1', -1), (' 7x', 7), ('', 0), ('x', 0), ('99999999999', 2**31 - 1): yield f'number {text!r}', 'I', text.encode(), (str(n),)
    yield 'clients at once', 'C', b'', ('64',)
    song = ('Lied & Sång 歌', 'Künstler', 'Album', 'http://192.0.2.1/a.jpg')
    full, bare, none = didl(f'<item id="1">{TAGS}{RES}</item>'), didl(f'<item id="1">{TAGS}</item>'), ('-1', *[''] * 6)
    G = subscription
    yield G('the 64th', 63, 0, 0, 0, 'Second-1800', '200', '64, Second-1800')
    yield G('the 65th', 64, 0, 0, 0, 'Second-1800', '500', '64, ')
    yield G('renew at the limit', 64, 1799, 0, 0, 'Second-7200', '200', '64, Second-1801', what=1)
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
    item, fields = '<item id="1"><dc:title>x</dc:title>', '<desc><a><b>c</b></a></desc>'
    for name, inside, n in (('one', item + fields + '</item>', 1), ('three in a container', '<container id="2">' + (item + '</item>')*3 + '</container>', 3),
                            ('two', (item + '</item>')*2, 2), ('20 in one another', item*20 + '</item>'*20, 7)):
        yield f'items, {name}', 'N', didl(inside).encode(), (str(n),)
    yield 'XML, 100 levels', 'N', b'<a>'*100 + b'</a>'*100, ('0',)
    yield 'XML, 101 levels', 'N', b'<a>'*101 + b'</a>'*101, ('-1',)
    for size, want in (262143, ('1', *song, '', '')), (262144, none):
        yield f'metadata of {size} bytes', '0', full.replace('</DIDL-Lite>', ' '*(size - len(full.encode())) + '</DIDL-Lite>').encode(), want
    track = {k: f'{k} é' for k in FIELDS} | {'trackURIs': ['http://192.0.2.1/a.flac', 'http://192.0.2.1/b.flac'], 'HQ': 1}

    def texts(t):
        """Its fields: a list's first, and none for one that is missing or no text."""
        values = [v[0] if isinstance(v, list) else v for v in (t.get(k) for k in FIELDS)]
        return [v if isinstance(v, str) else '' for v in values]

    def printed(x, tabs=1):
        """JSON as the library prints it."""
        if isinstance(x, list): return '[' + ', '.join(printed(v, tabs + 1) for v in x) + ']'
        if not isinstance(x, dict): return json.dumps(x, ensure_ascii=False)
        return '{\n' + ',\n'.join('\t'*tabs + f'"{k}":\t' + printed(v, tabs + 1) for k, v in x.items()) + ('\n' if x else '') + '\t'*(tabs - 1 if x else tabs - 2) + '}'

    def reply(tracks):
        """The reply that lists them: each track's texts, with one address."""
        listed = [dict(zip(FIELDS, texts(t))) | {'HQ': False, 'SQ': False} for t in tracks]
        return printed({'TracksMetaData': [t | {'trackURIs': [t['trackURIs']]} for t in listed]})

    T = lambda name, *tracks: (f'tracks, {name}', 'T', json.dumps({'TracksMetaData': list(tracks)}).encode(),
                               ('1', '1', '0', '1', '0', reply(tracks), *[x for t in tracks for x in (printed(t), *texts(t))]))
    yield T('two', track, track | {'title': '歌'})
    yield T('none')
    for k in FIELDS:
        yield T(f'no {k}', {a: v for a, v in track.items() if a != k}, track)
        for wrong in ([5],) if k == 'trackURIs' else (5, None, {}):
            yield T(f'{k} as {json.dumps(wrong)}', track | {k: wrong}, track)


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
    numbers = {'J': 2, 'T': 5, 'Q': 2, 'B': 3, 'G': 2, 'W': 2}.get(kind, 1)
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
        if STOCK:
            groups = [(root, [c]) for c in cs]
        else:
            stock = work/'stock'
            unpack(BUILD/'stock.squashfs', stock)
            groups = [(root, cs), (stock, list(addresses(stock=True)))]
        for image, some in groups:
            got, end = answers(exe, image, work, some)
            for i, (name, kind, _, want) in enumerate(some):
                have = shown(kind, got[i][1].split(',')[1:]) if i < len(got) else end
                if have != want:
                    failures += 1
                    print(f'FAIL {image.name} {name}: {have}, want {want}')
    print('stock' if STOCK else 'patched and stock address comparison', 'failures', failures, 'of', sum(len(some) for _, some in groups))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
