#!/usr/bin/env python3
"""Songs from a web server in the real hciplayer (hci_emu.py), the server a table of replies: a good song plays as the same
file does, a seek goes on from the new place, and a reply that can't be true (tools/peq.py WEB_REPLIES, docs/internals.md#web-replies)
ends the song and leaves the player running.
Usage: test/hci_http.py BUILD_DIR [PLAYER]  (PLAYER: another hciplayer, to see old code fail)"""
import errno, gzip, pathlib, random, re, shutil, ssl, struct, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from unicorn.mips_const import UC_MIPS_REG_A1
from hci_emu import Emu, scratch

build = pathlib.Path(sys.argv[1]).resolve()
player = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else build/'peq'/'hciplayer'
work, root, aud = build/'hci_http', build/'hci_http'/'root', build/'hci_http'/'aud'
RATE, SECONDS = 44100, 4
SEGMENT = 1460  # what one recv gives after a reply's first piece
UNPACK = 0x429d44  # the vendor's gunzip: a reply's body, and where its size is


class Web(Emu):
    """An Emu whose internet sockets reach site: {path: the whole reply}. asked: each request's path and first byte."""
    def __init__(self, site):
        super().__init__(player, root, work, log=work/'player.log', fsmap={'/mnt/mmc': str(aud)}, auth_off=True)
        self.site, self.asked, self.most, self.sound, self.unpacked = site, [], 0, bytearray(), []
        self.on_write = lambda e, data, n, p: self.sound.extend(data)
        self.watch_fn(UNPACK, lambda e: e.unpacked.append(e.r32(e.u.reg_read(UC_MIPS_REG_A1))))
        self.run_for(0.3)
    def web(self, fd): return self.fds.get(fd, {}).get('web')
    def sys_socket(self, dom, ty, proto, _):
        fd = super().sys_socket(dom, ty, proto, _)
        if dom != 1: self.fds[fd] = {'web': {'request': b'', 'reply': b'', 'first': True}}
        return fd
    def sys_4173(self, fd, level, name, value):  # getsockopt: SO_ERROR
        self.w32(value, 0)
        return 0
    def sys_write(self, fd, buf, n, _):
        s = self.web(fd)
        if s is None: return super().sys_write(fd, buf, n, _)
        self.take(s, bytes(self.u.mem_read(buf, n)))
        return n
    def take(self, s, data):
        """What the player sent on connection s: a whole request gets its reply."""
        s['request'] += data
        if s['request'].endswith(b'\r\n\r\n'):
            path = s['request'].split()[1].decode()
            start = int((re.search(rb'Range: bytes=(\d+)-', s['request']) or [0, 0])[1])
            self.asked.append((path, start))
            reply = self.site.get(path, b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n')
            if start and reply.startswith(b'HTTP/1.1 200 OK\r\nContent-Type: audio/'):
                body = reply.split(b'\r\n\r\n', 1)[1]
                reply = (f'HTTP/1.1 206 Partial Content\r\nContent-Type: audio/mpeg\r\nContent-Range: bytes {start}-{len(body) - 1}/{len(body)}\r\n'
                         f'Content-Length: {len(body) - start}\r\n\r\n').encode() + body[start:]
            s.update(request=b'', reply=reply)
    def sys_recv(self, fd, buf, n, flags):
        s = self.web(fd)
        if s is None: return super().sys_recv(fd, buf, n, flags)
        self.most = max(self.most, n)
        d = s['reply'][:n if s['first'] else min(n, SEGMENT)]
        s.update(reply=s['reply'][len(d):], first=False)
        self.u.mem_write(buf, d)
        return len(d)
    def sys__newselect(self, nfds, r, w, e):
        asked = {p: struct.unpack('<32I', self.u.mem_read(p, 128)) for p in (r, w) if p}
        ready = {p: [fd for fd in range(nfds) if bits[fd // 32] >> fd % 32 & 1 and self.web(fd) is not None] for p, bits in asked.items()}
        if not any(ready.values()): return super().sys__newselect(nfds, r, w, e)
        for p, fds in ready.items():
            self.u.mem_write(p, struct.pack('<32I', *(sum(1 << fd % 32 for fd in fds if fd // 32 == i) for i in range(32))))
        return sum(map(len, ready.values()))
    def sys_poll(self, fds, n, timeout, _):
        asked = [(p, *struct.unpack('<iH', self.u.mem_read(p, 6))) for p in range(fds, fds + 8 * n, 8)]
        if not any(self.web(fd) is not None for _, fd, _ in asked): return super().sys_poll(fds, n, timeout, _)
        for p, _, events in asked: self.u.mem_write(p + 6, struct.pack('<H', events & 5))  # POLLIN, POLLOUT
        return n
    def start(self, name):
        self.send_cmd('{set-songurl\\%s|ss=0|0|0|1|17|90}' % (name if '://' in name else '/mnt/mmc/' + name))
    def play(self, name, limit=SECONDS + 3):
        """What a song from the server, or a file, puts out, and whether the player said it was over."""
        self.sound.clear()
        self.start(name)
        said = bytearray()
        def over():
            said.extend(b''.join(self.replies))
            self.replies.clear()
            self.send_cmd('{player-status\\request}')
            return b'exit' in said or b'error' in said
        done = self.until(over, limit)
        self.run_for(0.5)
        return bytes(self.sound), done


class Secure(Web):
    """The same site over TLS: server is an ssl.SSLContext, and each connection its own end of it, in memory."""
    def __init__(self, site, server):
        self.server = server
        super().__init__(site)
    def sys_socket(self, dom, ty, proto, _):
        fd = super().sys_socket(dom, ty, proto, _)
        if dom != 1:
            there, back = ssl.MemoryBIO(), ssl.MemoryBIO()
            self.fds[fd]['web'].update(there=there, back=back, tls=self.server.wrap_bio(there, back, server_side=True), met=False)
        return fd
    def take(self, s, data):
        s['there'].write(data)
        try:
            if not s['met']: s['tls'].do_handshake()
            s['met'] = True
            plain = {'request': s['request'], 'reply': b''}
            super().take(plain, s['tls'].read(1 << 16))
            s['request'] = plain['request']
            if plain['reply']: s['tls'].write(plain['reply'])
        except ssl.SSLWantReadError: pass
        s['reply'] += s['back'].read()
    def load_elf(self, b, base=0):
        """OpenSSL's hashes and ciphers are straight runs of up to 5,000 instructions, too long for Unicorn: split like libmad's."""
        top = super().load_elf(b, base)
        if base: return top
        lo, n = 0x6f0000, 0x130000 // 4
        code = struct.unpack(f'<{n}I', self.u.mem_read(lo, 4 * n))
        def turns(w): return w >> 26 in (1, 2, 3, 4, 5, 6, 7, 20, 21, 22, 23) or w >> 21 == 0x228 or (w >> 26 == 0 and w & 0x3f in (8, 9))
        ends = [turns(w) for w in code]
        aimed = {i + 1 + ((w & 0xffff) ^ 0x8000) - 0x8000 for i, w in enumerate(code) if w >> 26 in (1, 4, 5, 6, 7, 20, 21, 22, 23) or w >> 21 == 0x228}
        at, run = 0xfe00000, 0  # where a j from there reaches
        self.ensure(at, 0x10000)
        for i in range(n - 3):
            run = 0 if ends[i] or i in aimed else run + 1
            if run < 150 or any(ends[i - 1:i + 3]) or i + 1 in aimed or i + 2 in aimed: continue
            self.u.mem_write(at, struct.pack('<3I', code[i], 0x08000000 | (lo + 4 * i + 8) >> 2, code[i + 1]))
            self.u.mem_write(lo + 4 * i, struct.pack('<2I', 0x08000000 | at >> 2 & 0x3ffffff, 0))
            at, run = at + 12, -1
        return top
    def chance(self, fd): return self.fds.get(fd, {}).get('dev', '').endswith('random')  # OpenSSL reads /dev/urandom until it has enough
    def sys_4108(self, fd, *_): return 0 if self.chance(fd) else -errno.ENOSYS  # fstat
    def sys_poll(self, fds, n, timeout, _):
        fd, events = struct.unpack('<iH', self.u.mem_read(fds, 6))
        if n != 1 or not self.chance(fd): return super().sys_poll(fds, n, timeout, _)
        self.u.mem_write(fds + 6, struct.pack('<H', events & 1))
        return 1
    def sys_read(self, fd, buf, n, _):
        if self.chance(fd):
            self.u.mem_write(buf, random.randbytes(n))
            return n
        return super().sys_read(fd, buf, n, _) if self.web(fd) is None else self.sys_recv(fd, buf, n, 0)


def https(key, ciphers, *about):
    """A TLS 1.2 server with a new key of this kind, such as rsa:2048, and its certificate; about: more of openssl req's arguments."""
    subprocess.run(['openssl', 'req', '-x509', '-nodes', '-newkey', *key.split(), '-keyout', aud/'key.pem', '-out', aud/'cert.pem', '-days', '30', *about], check=True, stderr=subprocess.DEVNULL)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.maximum_version = ssl.TLSVersion.TLSv1_2
    server.set_ciphers(ciphers)
    server.load_cert_chain(aud/'cert.pem', aud/'key.pem')
    return server


def check(ok, what):
    print(('ok   ' if ok else 'FAIL ') + what, flush=True)
    if not ok: failures.append(what)


if __name__ == '__main__':
    failures = []
    scratch(build, work, root, aud)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'anoisesrc=d={SECONDS}:c=pink:r={RATE}:seed=5:a=0.4', '-ac', '2',
                    '-c:a', 'libmp3lame', '-b:a', '128k', aud/'a.mp3'], check=True)
    song = (aud/'a.mp3').read_bytes()
    wav = subprocess.run(['ffmpeg', '-v', 'error', '-i', aud/'a.mp3', '-f', 'wav', '-'], check=True, stdout=subprocess.PIPE).stdout  # to a pipe, so it gives no length and is read to its end
    def reply(kind, body, extra='', status='200 OK', length=None):
        length = f'Content-Length: {len(body) if length is None else length}\r\n' if length != '' else ''
        return f'HTTP/1.1 {status}\r\nContent-Type: {kind}\r\n{extra}{length}\r\n'.encode() + body
    packed, zipped = gzip.compress(song), 'Content-Encoding: gzip\r\n'
    playlist = lambda *names: reply('application/vnd.apple.mpegurl', ('#EXTM3U\n#EXT-X-TARGETDURATION:4\n' + ''.join(f'#EXTINF:4,\n{n}\n' for n in names) + '#EXT-X-ENDLIST\n').encode())
    chunked = 'Transfer-Encoding: chunked\r\n'
    # its size's line ends with FFmpeg's 4096-byte buffer, so what follows is read to the size given
    minus = lambda more: reply('audio/mpeg', b'-ffff0000\r\n', chunked + more, length='')
    site = {'/a.mp3': reply('audio/mpeg', song), '/long.mp3': reply('audio/mpeg', song, 'X: ' + 'A' * 100000 + '\r\n'), '/gzip.mp3': reply('audio/mpeg', packed, zipped),
            '/moved.mp3': reply('text/html', b'', 'Location: /a.mp3\r\n', '302 Found'),
            '/list': playlist('chunks'), '/chunks': reply('audio/wav', b'%x\r\n' % len(wav) + wav + b'\r\n0\r\n\r\n', chunked, length=''),
            # and what can't be true
            '/short': reply('audio/mpeg', b'A' * 3000, zipped, length=1), '/none': reply('audio/mpeg', b'A' * 3000, zipped, length=''),
            '/closed': reply('audio/mpeg', b'A' * 10, zipped, length=100000),
            '/relative': reply('text/html', b'', 'Location: a/b.mp3\r\n', '302 Found'), '/endless': b'HTTP/1.1 200 OK\r\nX: ' + b'A' * 140000,
            '/below': playlist('chunks', 'minus'),
            '/minus': minus('X: ' + 'A' * (4096 - len(minus('X: \r\n'))) + '\r\n') + b'A' * 70000}
    whole, done = Web(site).play('a.mp3')
    assert done and len(whole) == SECONDS * RATE * 4, 'the complete local reference song must play'
    for name in '/a.mp3', '/long.mp3', '/moved.mp3', '/list':
        e = Web(site)
        pcm, done = e.play('http://127.0.0.1' + name)
        # from a server MPlayer's reader keeps the encoder's own samples; the playlist's song is a WAV, as unicorn can't run FFmpeg's MP3 decoder
        ok = whole in pcm if name != '/list' else pcm == wav[-SECONDS * RATE * 4:]
        check(done and ok, f'{name}: plays, {len(pcm) // 4} of {len(whole) // 4} frames ({e.asked})')
    e = Web(site)
    pcm, done = e.play('http://127.0.0.1/gzip.mp3')
    check(done and pcm and set(e.unpacked) == {len(packed)}, f'/gzip.mp3: unpacked whole, {e.unpacked} of {len(packed)} bytes')
    e = Web(site)
    e.start('http://127.0.0.1/a.mp3')
    e.run_for(0.5)
    for at in 2, 1:
        e.send_cmd('{mcl-seek\\%d}' % at)
        e.run_for(0.2)
    e.sound.clear()
    e.run_for(SECONDS)
    check(len(e.sound) > RATE * 4 and e.asked[-1][1], f'a seek plays on from the new place: {len(e.sound) // 4} frames ({e.asked})')
    # an ordinary server's keys: RSA, an elliptic curve, a Diffie-Hellman prime of 2,048 bits, and a list of revocation lists
    site['/a.wav'] = reply('audio/wav', wav)
    lists = ['-subj', '/O=' + 'x' * 60 + '/CN=127.0.0.1', '-addext', 'crlDistributionPoints=' + ','.join(f'URI:http://127.0.0.1/{i}' for i in range(4))]
    for what, key, ciphers, more in (('RSA', 'rsa:2048', 'ECDHE-RSA-AES128-GCM-SHA256', lists), ('a curve', 'ec -pkeyopt ec_paramgen_curve:prime256v1', 'ECDHE-ECDSA-AES128-GCM-SHA256', lists[:2]),
                                     ('Diffie-Hellman', 'rsa:2048', 'DHE-RSA-AES128-SHA256', lists[:2])):
        server = https(key, ciphers, *more)
        if what == 'Diffie-Hellman':
            subprocess.run(['openssl', 'genpkey', '-genparam', '-algorithm', 'DH', '-pkeyopt', 'group:ffdhe2048', '-out', aud/'dh.pem'], check=True, stderr=subprocess.DEVNULL)
            server.load_dh_params(aud/'dh.pem')
        e = Secure(site, server)
        e.start('https://127.0.0.1/a.wav')  # not play(): asked for its status while it connects, the emulated player never gets on
        done = e.until(lambda: b'exit' in b''.join(e.replies), SECONDS + 3)
        check(done and e.sound == wav[-SECONDS * RATE * 4:], f'https, {what}: plays, {len(e.sound) // 4} frames ({e.asked})')
    for name in '/short', '/none', '/closed', '/relative', '/endless', '/below':
        e = Web(site)
        pcm, done = e.play('http://127.0.0.1' + name)
        if name == '/below':  # a song, then a chunk of a size under 0
            check(done and pcm == wav[-SECONDS * RATE * 4:] and e.asked[-1][0] == '/minus', f'{name}: plays, {len(pcm) // 4} frames, and ends')
            check(e.most <= 32768, f'{name}: no more asked for than its buffer holds, {e.most} bytes')
        else: check(done and not pcm and not e.unpacked, f'{name}: ends with no sound')
        check(e.play('a.mp3')[0] == whole, f'{name}: the next song plays')
    assert not failures, f'{len(failures)} failed: {failures}'
    shutil.rmtree(work)
    print('hci_http: all passed')
