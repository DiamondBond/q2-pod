"""Run the installed player's stream lookup, format registration and FLAC parser for test/build.py."""
import random
import struct
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.mips_const import UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_PC, UC_MIPS_REG_RA, UC_MIPS_REG_S1, UC_MIPS_REG_SP, UC_MIPS_REG_V0
from mips import machine, player, helpers, stub_calls, HEAP, STACK

LOOKUP, FOUND, NEXT, NONE = 0x4a5a80, 0x4a5bb0, 0x4a5b94, 0x4a5ba4  # open_stream_full: an entry in $s1 knows the scheme; the next one; no more
STRSTR, STRLEN, STRNCMP = 0xadc3d0, 0xadc690, 0xadc470


def opens(image, url):
    """The open function of each entry open_stream_full finds for an address, in turn."""
    u, found = machine(image, 0x2000000), []
    u.mem_write(0x2001000, url.encode() + b'\0')
    def text(at):
        b = bytes(u.mem_read(at, 256))
        return b[:b.index(0)]
    def stub(u, pc, size, _):
        a, b, n = (u.reg_read(r) for r in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2))
        if pc == FOUND:  # as if its open had said the address isn't for it
            found.append(struct.unpack('<I', u.mem_read(u.reg_read(UC_MIPS_REG_S1) + 16, 4))[0])
            u.reg_write(UC_MIPS_REG_PC, NEXT)
            return
        if pc == STRLEN: r = len(text(a))
        elif pc == STRSTR: r = 0 if (i := text(a).find(text(b))) < 0 else a + i
        elif pc == STRNCMP: r = int(text(a)[:n] != text(b)[:n])
        else: return
        u.reg_write(UC_MIPS_REG_V0, r)
        u.reg_write(UC_MIPS_REG_PC, u.reg_read(UC_MIPS_REG_RA))
    u.hook_add(UC_HOOK_CODE, stub)
    u.reg_write(UC_MIPS_REG_A0, 0x2001000), u.reg_write(UC_MIPS_REG_SP, 0x2008000), u.reg_write(UC_MIPS_REG_RA, 0x2000000)
    u.emu_start(LOOKUP, NONE, count=100000)
    assert u.reg_read(UC_MIPS_REG_PC) == NONE
    return found


def check_streams(old, new, ps):
    for url, want in {'http://a/x.mp3': [0x4c15f4, 0x4c1730], 'http_proxy://a:80/http://b/x': [0x4c15f4, 0x4c1730], 'https://a/x.flac': [0x4b1880],
                      '/mnt/mmc/a:b/x.flac': [0x4aa5b0], 'file:///mnt/mmc/x.mp3': [0x4aa5b0]}.items():
        assert opens(new, url) == want and set(want) <= set(opens(old, url)), url
    for scheme in 'bd mms mmsu mmst mmsh mmshttp MMS unsv icyx noicyx pnm rtsp rtp udp ftp mpst ffmpeg rtmp cue null mf'.split():
        assert opens(old, scheme + '://a/x') and not opens(new, scheme + '://a/x'), scheme
    # lavf_hls: only a song from the web may be a playlist, and the network is started for that one alone
    u, begun = player(new), []
    w, _, _, _, cstr, call = helpers(u)
    stub_calls(u, (0x573300, ps['peq_lib_strncasecmp']), lambda at, a, b, n, _: begun.append(1) or 0 if at == 0x573300 else cstr(a)[:n].lower() != cstr(b)[:n].lower())
    w(HEAP + 0x5c, HEAP + 0x100)
    for url, web in {b'http://a/x.m3u8': 1, b'https://a/x': 1, b'HTTPS://a/x': 1, b'/mnt/mmc/x.m4a': 0, b'/mnt/mmc/http/x.mp3': 0, b'file:///x.mp3': 0,
                     b'http.m3u8': 0, b'httpx://a/x': 0, b'http://': 0, b'https:///x': 0, b'http://?x': 0, b'http://#x': 0, b'': 0}.items():
        begun.clear()
        u.mem_write(HEAP + 0x100, url + b'\0')
        assert (call(ps['lavf_hls'], HEAP), len(begun)) == (web, web), url
    w(HEAP + 0x5c, 0)
    begun.clear()
    assert not call(ps['lavf_hls'], HEAP) and not call(ps['lavf_hls'], 0) and not begun


def check_registrations(old, new, decoders_out, formats_out):
    """The stock registration calls in order, minus the removed ones. Check the retained names as well as the call sites."""
    def registered(image, decoders):
        u, seen = player(image), []
        _, read, _, _, cstr, call = helpers(u)
        def register(address, entry, *_):
            seen.append((u.reg_read(UC_MIPS_REG_RA) - 8, cstr(read(entry)).decode()))
            return 0
        stub_calls(u, (0x413490 if decoders else 0x4f3e28,), register)
        if decoders:
            call(0x57fdd0)  # avcodec_register_all
        else:
            u.reg_write(UC_MIPS_REG_SP, STACK)
            u.emu_start(0x4cea6c, 0x4dcea0, count=100000)  # av_register_all, up to its first protocol registration
            assert u.reg_read(UC_MIPS_REG_PC) == 0x4dcea0
        return seen
    for decoders, edits, count in ((True, decoders_out, 69), (False, formats_out, 20)):
        was, now = (registered(image, decoders) for image in (old, new))
        removed = {a for a, _, _ in edits}
        assert len(now) == count and len(was) == count + len(removed)
        assert now == [d for d in was if d[0] not in removed]
        names = {name for _, name in now}
        if decoders:
            assert set('aac alac ape ac3 dca dsd_lsbf dsd_msbf flac mp2 mp3 opus pcm_s16le tak vorbis wavpack wmav1 wmav2 wmapro wmalossless wmavoice'.split()) <= names
        else:
            assert names == set('aac ac3 aiff ape asf dsf dts dtshd flac hls,applehttp iff loas mov,mp4,m4a,3gp,3g2,mj2 mp3 mpegts ogg spdif tak wav wv'.split())


def check_mp4(old, new, ps):
    """libavformat's MP4 reader at the edges of what an atom, the file and the player have room for."""
    from unicorn.mips_const import UC_MIPS_REG_A3, UC_MIPS_REG_GP, UC_MIPS_REG_S1, UC_MIPS_REG_S5, UC_MIPS_REG_S7, UC_MIPS_REG_V1
    context, io, table = HEAP, HEAP + 0x1000, HEAP + 0x2000
    def keys(image, count, sizes, atom, kind=b'mdta'):
        """mov_read_keys: its answer, how much it wrote past the table of names, and each name's room and length read."""
        u, asked, given, skipped, logged = player(image), iter((count, *sizes)), [], [], []
        w, r, _, _, _, call = helpers(u)
        def answer(at, a, b, c, d, *_):
            u.reg_write(UC_MIPS_REG_A3, 0x5a5a5a5a)
            if at == 0x4dfcbc: skipped.append(d)  # avio_skip: the high half of how much
            if at == 0x6f229c: logged.append(a)
            if at == 0x4e3040: return next(asked, 0)  # avio_rb32
            if at == 0x4e2904: return int.from_bytes(kind, 'little')  # avio_rl32
            if at == 0x6f5494:  # av_mallocz, of the table and then of each name
                given.append([a, 0])
                return table if len(given) == 1 else HEAP + 0x100000
            if at == 0x4e1f58: given[-1][1] = c  # avio_read
            return 0
        stub_calls(u, (0x4dfcbc, 0x4e3040, 0x4e2904, 0x6f5494, 0x4e1f58, 0x6f229c), answer)
        w(STACK + 16, atom, 0)
        result = call(0x516a94, context, io, 0, 0)
        assert not any(skipped) and (image is old or not logged), (count, sizes[:1], atom)
        past = sum(r(table + 4 * i) != 0 for i in range(max(given[0][0] // 4, 0), len(sizes) + 1)) if given else 0
        return result, past, given[1:]
    for count, sizes, atom in ((0, (), 8), (1, (8,), 16), (2, (9, 30), 47), (3, (8, 8, 8), 32), (50, (20,) * 50, 1008)):
        want = (0, 0, [[n - 7, n - 8] for n in sizes])
        assert keys(new, count, sizes, atom) == keys(old, count, sizes, atom) == want, (count, atom)
        assert keys(new, count, sizes, atom, b'udta')[:2] == keys(old, count, sizes, atom, b'udta')[:2] == (0, 0)
    for count, sizes, atom in ((1, (8,), 15), (4, (8,) * 4, 32), (0x3fffffff, (9,) * 40, 400), (0xffffffff, (9,), 400), (2, (0,), 47), (2, (7,), 47), (2, (48,), 47), (2, (0x6000000,), 47)):
        assert keys(new, count, sizes, atom)[:2] == (0xbebbb1b7, 0), (count, sizes[0], atom)
    assert keys(old, 0x3fffffff, (9,) * 40, 400)[1] and keys(old, 2, (0x6000000, 9), 47)[2][0][0] == 0x6000000 - 7
    def goes(image, start, *ends, regs=(), words=(), kept=()):
        """Which of ends stock's code reaches from start, and what is in the registers and words of kept there."""
        u, reached = player(image), []
        w, r, _, _, _, _ = helpers(u)
        for at, *v in words: w(at, *v)
        for reg, v in ((UC_MIPS_REG_SP, STACK), *regs): u.reg_write(reg, v)
        for end in ends: u.hook_add(UC_HOOK_CODE, lambda u, at, *_: reached.append(at) or u.emu_stop(), None, end, end)
        def fields(at, *_): return size if at == 0x4dfcdc and not u.reg_write(UC_MIPS_REG_V1, size >> 32) else 0
        size = 1000
        stub_calls(u, (0x4dfcdc, 0x4df8cc, 0x6f229c), fields)
        u.emu_start(start, 0, count=1000)
        return (reached[0], *(u.reg_read(at) if at < 1000 else r(at) for at in kept)) if kept else reached[0]
    for streams in 0, 999, 1000, 100000:  # avformat_new_stream: on, or none
        at = [goes(i, 0x572d58, 0x572d70, 0x572fe0, regs=[(UC_MIPS_REG_A0, context)], words=[(context + 0x18, streams)]) for i in (old, new)]
        assert at == [0x572d70, 0x572d70 if streams < 1000 else 0x572fe0], streams
    for items, atom in (0, 24), (1, 36), (3, 60), (3, 24), (4, 24), (65535, 44), (65535, 65535 * 12 + 24):  # mov_read_sidx: its table, or the way out
        at = [goes(i, 0x513aec, 0x513b04, 0x513dbc, regs=[(UC_MIPS_REG_S7, table)], words=[(table + 4, items), (STACK + 0x78, atom, 0)]) for i in (old, new)]
        assert at == [0x513b04, 0x513b04 if items * 8 <= atom else 0x513dbc], (items, atom)
    for used in 0, 1:  # mov_read_mfra: the fragment index at the file's end is never read
        at = [goes(i, 0x513e18, 0x513e24, 0x513ef8, regs=[(UC_MIPS_REG_A0, context)], words=[(context + 0xbc, used)]) for i in (old, new)]
        assert at == [0x513e24 if used else 0x513ef8, 0x513ef8]
    for samples, flags in (1000, 0), (1001, 0), (250, 0x200), (251, 0x200), (0xffffffff, 0x200):  # mov_read_trun, a file of 1000 bytes
        regs = (UC_MIPS_REG_V0, samples), (UC_MIPS_REG_S5, context), (UC_MIPS_REG_S1, flags)
        (_, _, stock), (at, error, count) = [goes(i, 0x515834, 0x515854, 0x515efc, regs=regs, words=[(context + 4, context + 0x100), (context + 0x110, io)], kept=(UC_MIPS_REG_V0, STACK + 0x4c)) for i in (old, new)]
        assert count == stock == samples and (at == 0x515854 if samples * (4 if flags else 1) <= 1000 else (at, error) == (0x515efc, 0xbebb0000)), (samples, flags)
    u = player(new)
    w, _, _, _, _, call = helpers(u)
    def place(at, *_):
        value = size if at == 0x4dfcdc else pos  # avio_size, avio_tell
        u.reg_write(UC_MIPS_REG_V1, value >> 32 & 0xffffffff)
        return value
    stub_calls(u, (0x4dfcdc, 0x4df8cc), place)
    streams = [HEAP + 0x4000, HEAP + 0x5000]
    w(context + 4, context + 0x100), w(context + 0x110, io), w(context + 0x118, 2, table), w(table, *streams)
    MB = 1 << 20
    for size, pos, had, flags, n, fits in (
            (5000, 0, (0, 0), 0, 0, 1), (5000, 0, (0, 0), 0, 5000, 1), (5000, 0, (0, 0), 0, 5001, 0), (5000, 0, (3000, 0), 0, 2000, 1), (5000, 0, (3000, 0), 0, 2001, 0),
            (5000, 0, (2500, 2500), 0, 1, 0), (5000, 0, (2500, 2500), 0, 0, 1), (5000, 0, (0, 0), 0x100, 1250, 1), (5000, 0, (0, 0), 0x300, 626, 0), (5000, 0, (0, 0), 0x300, 625, 1),
            (5000, 0, (0, 0), 0xf00, 312, 1), (5000, 0, (0, 0), 0xf00, 313, 0), (5000, 0, (0, 0), 0x5, 5000, 1), (5000, 0, (0, 0), 0xf00, 0x10000001, 0), (5000, 0, (0, 0), 0, 0xffffffff, 0),
            (1 << 33, 0, (0, 0), 0, 0xffffffff, 1), (1 << 33, 0, (0, 0), 0xf00, 0x20000001, 0),
            (-1, 700, (0, 0), 0, MB + 700, 1), (-1, 700, (0, 0), 0, MB + 701, 0), (0, 700, (MB, 0), 0, 700, 1), (-1, 700, (MB, 700), 0, 1, 0), (-1, 700, (0, 0), 0x200, 0xffffffff, 1)):
        for stream, entries in zip(streams, had): w(stream + 0x194, entries)
        assert call(ps['trun_fits'], context, flags, n) == fits, (size, pos, had, hex(flags), n)


def check_dsd(new, ps):
    """The library may have no size for a web stream, or return an SACD handle with an incomplete area."""
    from unicorn.mips_const import UC_MIPS_REG_V1
    u = player(new)
    w, _, _, _, _, call = helpers(u)
    def reply(address, *_):
        value = {0x4e403c: chunk, 0x4dfcdc: size, 0x4df8cc: pos}[address]
        u.reg_write(UC_MIPS_REG_V1, (value >> 32) & 0xffffffff)
        return value
    stub_calls(u, (0x4e403c, 0x4dfcdc, 0x4df8cc), reply)
    for chunk, size, pos, want in ((12, 100, 99, 1), (12, 100, 101, 0), (12, 100, -1, 0), (12, -1, 99, 12),
                                   (1 << 34, 1 << 35, 30, 1 << 34), (1 << 63, -1, 30, 0)):
        low = call(ps['iff_size'], HEAP)
        assert low | u.reg_read(UC_MIPS_REG_V1) << 32 == want, (chunk, size, pos)
    first, second, closed = HEAP + 0x8000, HEAP + 0x9000, []
    stub_calls(u, (0x46a500, 0x46a380), lambda at, handle, *_: HEAP if at == 0x46a500 else closed.append(handle) or 0)
    lists = HEAP + 0xa000
    # the area played, and each area's contents, places and times: the first's places and the second's times aren't read
    for stereo, index, a, b, want in ((-1, 1, (first, lists, lists), (second, lists, lists), 5), (-1, 1, (first, 0, lists), (second, lists, 0), 5), (0, -1, (first, lists, lists), (0, 0, 0), 8),
                                      (-1, 1, (first, lists, lists), (0, lists, lists), 0), (-1, 1, (0, lists, lists), (second, lists, lists), 0), (-1, 2, (first, lists, lists), (second, lists, lists), 0),
                                      (-1, 1, (first, lists, 0), (second, lists, lists), 0), (-1, 1, (first, lists, lists), (second, 0, lists), 0),
                                      (0, -1, (first, 0, lists), (0, 0, 0), 0), (0, -1, (first, lists, 0), (0, 0, 0), 0)):
        w(HEAP + 0x50, stereo & 0xffffffff, index & 0xffffffff, 2)
        w(HEAP + 0x68, *a), w(HEAP + 0x68 + 0x37f0, *b)
        u.mem_write(first + 0x45, b'\x08'), u.mem_write(second + 0x45, b'\x05')
        closed.clear()
        assert call(ps['iso_open'], 0, 0) == (HEAP if want else 0)
        assert closed == ([] if want else [HEAP])
        if want: assert u.mem_read(first + 0x45, 1) == u.mem_read((first if stereo == 0 else second) + 0x45, 1) == bytes([want])


def check_song_tables(old, new):
    """Each limit on a Vorbis, APE, WavPack or TAK song's own numbers, at its edges, beside stock's."""
    from unicorn.mips_const import UC_MIPS_REG_A3, UC_MIPS_REG_FP, UC_MIPS_REG_S0, UC_MIPS_REG_S6
    head, context = HEAP + 0x1000, HEAP + 0x2000
    def goes(image, start, *ends, regs=(), words=()):
        """Which of ends the player's code reaches from start."""
        u, reached = player(image), []
        w, *_ = helpers(u)
        for at, *v in words: w(at, *v)
        for reg, v in ((UC_MIPS_REG_SP, STACK), *regs): u.reg_write(reg, v)
        for end in ends: u.hook_add(UC_HOOK_CODE, lambda u, at, *_: reached.append(at) or u.emu_stop(), None, end, end)
        u.emu_start(start, 0, count=100)
        return reached[0]
    for index in 0, 255, 32767, 32768, 65535, 65536, 0xffffffff:  # build_table: a sub-table's place, below 0 an error
        at = [goes(i, 0x597324, 0x597330, 0x59748c, 0x5974d4, regs=[(UC_MIPS_REG_V0, index), (UC_MIPS_REG_S6, context)]) for i in (old, new)]
        assert at == [0x597330 if index < 1 << 31 else 0x5974d4, 0x597330 if index < 32768 else 0x59748c], index
    for frames, seeks, last in ((1, 1, 73728), (466034, 466034, 1), (524287, 2097151, 1179648), (1, 1, 2097151), (524288, 524288, 1), (1, 2097152, 1), (1, 1, 2097152), (1, 1, 0xffffffff), (0x7ffffff, 0x7ffffff, 1)):
        at = [goes(i, 0x4cf9e0, 0x4cfa24, 0x4d029c, 0x4d05a8, regs=[(UC_MIPS_REG_S0, head)], words=[(head + 0x24, seeks * 4), (head + 0x50, last, frames)]) for i in (old, new)]
        assert (at[0] == 0x4cfa24, at[1] == 0x4cfa24) == (frames < 0x3ffffff, frames < 524288 and seeks < 2097152 and last < 2097152), (frames, seeks, last)
    for channels in 0, 1, 5:  # wavpack_decode_block: a block too many, after so many channels
        at = [goes(i, 0x626a1c, 0x624634, 0x626a2c, regs=[(UC_MIPS_REG_FP, HEAP)], words=[(context + 0x48, channels), (STACK + 0x84, context)]) for i in (old, new)]
        assert at == [0x624634, 0x624634 if channels else 0x626a2c], channels
    def segment(image, mode, count, room, data):
        """TAK's decode_segment of so many samples from a packet of room bits: its answer, the samples, the bits read and how far past data it read."""
        u, last = player(image), [0]
        w, r, _, _, _, call = helpers(u)
        packet, out = HEAP + 0x10000, HEAP + 0x100000
        stub_calls(u, [0xadd0c0], lambda _, to, value, n, *_args: u.mem_write(to, bytes([value]) * n) or to)  # memset
        u.mem_write(packet, data)
        w(context + 0x58, packet, packet + len(data), 0, room)
        u.hook_add(UC_HOOK_MEM_READ, lambda u, kind, at, size, *_: last.__setitem__(0, max(last[0], at + size - packet - len(data))), None, packet, packet + 0x80000)
        return call(0x60db5c, context, mode, out, count), bytes(u.mem_read(out, 4 * count)), r(context + 0x60), last[0]
    noise = bytes(random.Random(5).randrange(256) for _ in range(4000))
    for mode in range(51):
        result, samples, used, _ = segment(old, mode, 64, 32000, noise)
        assert result == 0 and segment(new, mode, 64, 32000, noise)[:3] == segment(new, mode, 64, used, noise)[:3] == (0, samples, used), mode
    for mode, count in (50, 16384), (1, 16384), (25, 4096):
        assert segment(old, mode, count, 128, noise[:16])[3] > 400
        result, _, _, past = segment(new, mode, count, 128, noise[:16])
        assert result == 0xbebbb1b7 and past <= 16, (mode, past)


def check_flac_parser(old, new):
    # flac_parse's choice of a header, run on chains of every mix of scores: stock's, but for the best of those that score 0 or less
    # when nothing was read, unless it's the flush at the end
    from itertools import product
    from unicorn.mips_const import UC_MIPS_REG_S1, UC_MIPS_REG_S2, UC_MIPS_REG_S3, UC_MIPS_REG_S7, UC_MIPS_REG_V0
    parsers, context, at = [machine(image, 0x2000000) for image in (old, new)], 0x2000000, lambda i: 0x2000100 + 64 * i
    for scores in (s for n in range(4) for s in product((-11, -4, 0, 3, 10), repeat=n)):
        for taken, size in product((0, 1), repeat=2):
            chosen = []
            for u in parsers:
                u.mem_write(context, bytes(0x400))
                for i, score in enumerate(scores):
                    u.mem_write(at(i) + 8, struct.pack('<i', score)), u.mem_write(at(i) + 0x38, struct.pack('<I', at(i + 1) if i + 1 < len(scores) else 0))
                for reg, v in (UC_MIPS_REG_V0, at(0) if scores else 0), (UC_MIPS_REG_S1, 4096 + taken), (UC_MIPS_REG_S2, 4096), (UC_MIPS_REG_S3, size), (UC_MIPS_REG_S7, context): u.reg_write(reg, v)
                u.emu_start(0x5b7138, 0x5b7178, count=1000)
                chosen.append(struct.unpack('<I', u.mem_read(context + 12, 4))[0])
            best = at(scores.index(max(scores))) if scores else 0
            assert chosen == ([best, best] if scores and max(scores) > 0 else [0, 0 if taken or not size else best]), (scores, taken, size)


def check_shapes(old, new):
    """init_audio_codec's look at a song's channels, bytes a sample and rate, and libavformat's at a WAV's chunk names."""
    from unicorn.mips_const import UC_MIPS_REG_S0, UC_MIPS_REG_S5
    def goes(image, start, *ends, regs=(), words=()):
        """Which of ends the player's code reaches from start."""
        u, reached = player(image), []
        w, *_ = helpers(u)
        for at, *v in words: w(at, *v)
        for reg, v in regs: u.reg_write(reg, v)
        for end in ends: u.hook_add(UC_HOOK_CODE, lambda u, at, *_: reached.append(at) or u.emu_stop(), None, end, end)
        u.emu_start(start, 0, count=100)
        return reached[0]
    for channels, size, rate, plays, played in ((1, 1, 8000, 1, 1), (2, 2, 44100, 1, 1), (2, 3, 192000, 1, 1), (6, 4, 48000, 1, 1), (8, 8, 768000, 1, 1), (9, 2, 44100, 0, 1),
                                                (0x4000, 1, 44100, 0, 1), (2, 8163, 44100, 0, 1), (2, 9, 44100, 0, 1), (0, 2, 44100, 0, 0), (-1, 2, 44100, 0, 0), (2, 2, 0, 0, 0), (2, 2, -1, 0, 0), (2, -1, 44100, 0, 0)):
        at = [goes(i, 0x47f85c, 0x47f890, 0x47f924, 0x47f928, 0x47f960, 0x47f964, 0x47f968, regs=[(UC_MIPS_REG_S0, HEAP)], words=[(HEAP + 0x3c, rate & 0xffffffff, size & 0xffffffff, channels & 0xffffffff)]) for i in (old, new)]
        assert [x == 0x47f890 for x in at] == [played, plays] and (plays or at[1] == 0x47f960), (channels, size, rate)
    for name in b'SMV0', b'XMA2', b'fmt ', b'LIST':  # its picture chunk, then the names it goes on to
        at = [goes(i, 0x575b34, 0x575fcc, 0x575b50, 0x575f0c, regs=[(UC_MIPS_REG_S5, int.from_bytes(name, 'little')), (UC_MIPS_REG_SP, STACK)]) for i in (old, new)]
        assert at == {b'SMV0': [0x575fcc, 0x575f0c], b'XMA2': [0x575b50] * 2}.get(name, [0x575f0c] * 2), name


def check_packets(old, new, ps):
    """A packet with side data at its end through avcodec_decode_audio4, a codec of 4096 samples a packet stood in for, the
    object descriptors of an MPEG-TS program map, and a packet of no bytes."""
    MAGIC, (context, internal, codec, packet, frame, data, got) = bytes.fromhex('8c4d9d108e25e9fe'), (HEAP + 0x1000 * i for i in range(7))
    def side(kind, body, last=False):
        return body + struct.pack('>IB', len(body), kind | 0x80 * last)
    def decode(image, *bodies):
        """What the decoder is given of a packet, the samples left of its frame, and the frame's moves: from which sample, how many.
        The codec gives no frame of the packets before it."""
        u, given, moves, heap = player(image), [], [], [HEAP + 0x100000]
        w, r, _, _, _, call = helpers(u)
        def answer(at, a, b, c, d, count, *_):
            if at == 0xadc5e0: u.mem_write(a, bytes(u.mem_read(b, c)))
            if at == 0x7030e0: moves.append((struct.unpack('<i', struct.pack('<I', d))[0], count))
            if at == 0x2800000:
                given.append((r(d + 0x18) - data, r(d + 0x1c)))
                w(b + 0x4c, 4096), w(c, len(given) == len(bodies))
                return r(d + 0x1c)
            if at in (0x6f509c, 0x6f5494):
                heap[0] += 0x1000
                return heap[0]
            return a if at == 0xadc5e0 else 0
        # memcpy, av_samples_copy, the codec, av_malloc and av_mallocz; then av_frame_unref, av_log, the frame's own details and the packet's end
        stub_calls(u, (0xadc5e0, 0x7030e0, 0x2800000, 0x6f509c, 0x6f5494, 0x6ee540, 0x6f229c, 0x6eda90, 0x59500c), answer, 5)
        w(context + 12, codec), w(context + 0x1dc, 1), w(context + 0x40, internal), w(codec + 8, 1, 0, 0x20), w(codec + 0x58, 0x2800000)
        w(context + 0x1a0, 44100, 2)
        for body in bodies:
            w(packet + 0x18, data, len(body))
            u.mem_write(data - 16, bytes(16) + body)
            u.reg_write(UC_MIPS_REG_SP, STACK)
            size = call(0x6174ec, context, frame, got, packet)
            assert size == len(body), (hex(size), len(body))
        return given[-1], r(frame + 0x4c), moves
    song = bytes(range(200))
    for skip, left, moves in ((0, 4096, []), (1024, 3072, [(1024, 3072)]), (-4096, 4096, []), (-1, 4096, []), (-2**31, 4096, [])):
        body = song + side(70, struct.pack('<iIBB', skip, 0, 0, 0), True) + MAGIC
        assert decode(new, body) == ((0, 200), left, moves), skip
        stock = ((0, 200), left if skip >= 0 else 4096 - skip & 0xffffffff, moves if skip >= 0 else [(skip, 4096 - skip & 0xffffffff)])
        assert decode(old, body) == stock, skip
        assert decode(new, body, song) == ((0, 200), left, moves) and decode(old, body, song) == stock, skip  # it waits for the next frame
    two = song + side(70, struct.pack('<iIBB', 5, 0, 0, 0), True) + side(71, b'') + MAGIC
    assert decode(new, two) == decode(old, two) == ((0, 200), 4091, [(5, 4091)])
    assert decode(new, song) == decode(old, song) == ((0, 200), 4096, [])
    for ahead in range(1, 6):  # a list that goes on from 1 to 5 bytes before the packet's start is no list: the decoder gets the packet whole
        body = b'\0' * 4 + b'\x80' * 28
        body += struct.pack('>IB', len(body) - 5 + ahead, 70) + MAGIC
        assert decode(new, body) == ((0, len(body)), 4096, []), ahead
    def lists(image, *counts):
        """Where each object descriptor list of a program map is written, in entries of the array of 16, and the room it is told of."""
        u, seen = player(image), []
        w, r, _, _, _, _ = helpers(u)
        def parse(at, descr, *_):
            if at == 0x5250e4:
                seen.append(((r(descr + 0x98) - (STACK - 0x568 + 0x30)) // 68, r(descr + 0xa4)))
                w(descr + 0xa0, counts[len(seen) - 1])
            return 0
        stub_calls(u, (0x5250e4, 0xadd0c0, 0x6f229c, 0x4df0a8, 0x4df8cc), parse)
        w(context + 0x24, 0xffffffff), w(context + 0x3c, internal), w(internal + 4, codec), w(internal + 0x5c, 1, 1)
        about = bytes([0x1d, 4, 1, 2, 3, 4]) * len(counts)
        section = bytes([2, 0xb0, 0, 0, 1, 0xc1, 0, 0, 0xe1, 0]) + struct.pack('>H', 0xf000 | len(about)) + about + bytes(4)
        u.mem_write(data, section)
        for reg, v in (UC_MIPS_REG_A0, context), (UC_MIPS_REG_A1, data), (UC_MIPS_REG_A2, len(section)), (UC_MIPS_REG_SP, STACK): u.reg_write(reg, v)
        u.emu_start(0x5285d4, 0x5289e0, count=100000)
        assert u.reg_read(UC_MIPS_REG_PC) == 0x5289e0
        return seen
    assert lists(new, 16, 16) == lists(new, 1, 16) == [(0, 16)] and lists(old, 16, 16) == [(0, 16), (16, 16)]
    for counts in (1,), (16,), (0, 3), (0, 0): assert lists(new, *counts) == lists(old, *counts) == [(0, 16)] * len(counts)
    u, asked = player(new), []  # some_packet: one of some bytes is av_get_packet's, with its answer
    _, _, _, _, _, call = helpers(u)
    stub_calls(u, (0x5661cc,), lambda at, *args: asked.append(args[:3]) or 77)
    for size in (1, 4096, 2**31 - 1): assert call(ps['some_packet'], context, packet, size) == 77 and asked.pop() == (context, packet, size)
    for size in (0, 0xffffffff, 2**31): assert call(ps['some_packet'], context, packet, size) == 0xbebbb1b7 and not asked, size


def check_server_keys(old, new):
    """OpenSSL's limits on a server's keys: a curve by its name only, a prime of 1,024 to 10,000 bits, no name built for a revocation list."""
    from unicorn.mips_const import UC_MIPS_REG_GP, UC_MIPS_REG_S0, UC_MIPS_REG_S3
    a, b, c = (HEAP + 0x1000 * i for i in range(3))
    def reached(u, start, ends):
        found = []
        u.reg_write(UC_MIPS_REG_SP, STACK), u.reg_write(UC_MIPS_REG_GP, HEAP + 0x10000), u.mem_write(STACK + 0x18, struct.pack('<I', HEAP + 0x10000))
        for end in ends: u.hook_add(UC_HOOK_CODE, lambda u, at, *_: found.append(at) or u.emu_stop(), None, end, end)
        u.emu_start(start, 0, count=100)
        return found
    def curve(image, kind):
        """Where d2i_ECPKParameters goes for a key's parameters: a name (0), a curve written out (1), the issuer's (2)."""
        u = player(image)
        u.mem_write(a, struct.pack('<I', kind)), u.reg_write(UC_MIPS_REG_V0, a)
        return reached(u, 0x826eb4, (0x826f28, 0x826fe4, 0x827070, 0x826ed4))
    assert [curve(old, k) for k in range(3)] == [[0x826f28], [0x826fe4], [0x826ed4]]
    assert [curve(new, k) for k in range(3)] == [[0x826f28], [0x827070], [0x826ed4]]
    def prime(image, bits):
        u = player(image)  # $s3 is the connection, +0x58 its state, +0x344 the cipher, +0x20 whether it's for export
        u.mem_write(a + 0x58, struct.pack('<I', b)), u.mem_write(b + 0x344, struct.pack('<I', c)), u.mem_write(c + 0x20, struct.pack('<I', 0x81))
        for reg, v in (UC_MIPS_REG_V0, bits), (UC_MIPS_REG_S3, a): u.reg_write(reg, v)
        return reached(u, 0x781c40, (0x781a08, 0x781b68)) == [0x781a08]
    sizes = (0, 512, 1023, 1024, 2048, 8192, 10000, 10001, 16384, 500000)
    assert [n for n in sizes if prime(old, n)] == [1024, 2048, 8192, 10000, 10001, 16384, 500000]
    assert [n for n in sizes if prime(new, n)] == [1024, 2048, 8192, 10000]
    def point(image, kind):
        """DIST_POINT_set_dpname: its answer, and whether it copied the issuer's name."""
        u, copied = player(image), []
        w, r, _, _, _, call = helpers(u)
        w(0x7f5df8 + 0x321d98 - 0x7c10, 0x2800000), w(a, kind, b), w(a + 8, 0)
        stub_calls(u, (0x2800000,), lambda *_: copied.append(1) or 0)
        return call(0x7f5df8, a, c), copied
    assert [point(old, k) for k in range(2)] == [(1, []), (0, [1])]
    assert [point(new, k) for k in range(2)] == [(1, [])] * 2


def check_web(old, new, ps):
    """What came with a web reply's header, kept for the first reads; a redirect to an address url_new can't read; and a server's keys."""
    check_server_keys(old, new)
    from unicorn.mips_const import UC_MIPS_REG_S0, UC_MIPS_REG_S1, UC_MIPS_REG_S5
    kept, body, http, stream = (HEAP + 0x1000 * i for i in range(1, 5))
    def image(raw, given=HEAP + 0x8000):
        u = player(raw)
        w, r, _, _, _, call = helpers(u)
        def answer(at, a, b, c, d):
            if at == 0xadc5e0: u.mem_write(a, bytes(u.mem_read(b, c)))
            return given if at == 0xadc620 else a if at == 0xadc5e0 else 0
        stub_calls(u, (0xadc620, 0xadc5e0, 0xadcd50, 0x4465ec, 0x4bfde4), answer)  # malloc, memcpy, free, mp_msg, http_free
        u.mem_write(body, bytes(range(1, 101)) * 5)
        w(kept + 0x10, 0, 1000, 1000)  # the buffer before, read to its end
        return u, w, r, call
    for raw in old, new:
        u, w, r, call = image(raw)
        assert call(0x4c29d0, kept, body, 500) == 500
        assert (r(kept + 0x10), r(kept + 0x14), r(kept + 0x18)) == (HEAP + 0x8000, 500, 0 if raw is new else 1000)
        u, w, r, call = image(raw, 0)
        assert call(0x4c29d0, kept, body, 500) == 0xffffffff and (r(kept + 0x10), r(kept + 0x14)) == (0, 0 if raw is new else 1000)
        for given in HEAP + 0x8000, 0:  # http_seek's: its end, or its error's way out
            u, w, r, call = image(raw, given)
            w(http + 0x2c, body, 500), w(stream + 0x60, kept)
            for reg, v in (UC_MIPS_REG_S0, stream), (UC_MIPS_REG_S1, http), (UC_MIPS_REG_S5, 7), (UC_MIPS_REG_SP, STACK): u.reg_write(reg, v)
            reached = []
            for end in 0x4c2950, 0x4c2984: u.hook_add(UC_HOOK_CODE, lambda u, at, *_: reached.append(at) or u.emu_stop(), None, end, end)
            u.emu_start(0x4c2914, 0, count=20000)
            assert (reached, r(kept + 0x10), r(kept + 0x14)) == (([0x4c2984], given, 500) if given else ([0x4c2950], 0, 0 if raw is new else 1000))
            if raw is new and given: assert r(kept + 0x18) == 0
    u, w, r, call = image(new)
    assert call(0x4c29d0, kept, body, 500) == 500 and call(0x4c2a4c, 5, HEAP + 0x9000, 500, kept) == 500
    assert u.mem_read(HEAP + 0x9000, 500) == u.mem_read(body, 500)
    u, w, r, call = image(new)  # a header without its end: the parser's answer after its message
    u.reg_write(UC_MIPS_REG_S1, http), u.reg_write(UC_MIPS_REG_SP, STACK)
    answers = []
    u.hook_add(UC_HOOK_CODE, lambda u, *_: answers.append(u.reg_read(UC_MIPS_REG_V0)) or u.emu_stop(), None, 0x4c0ac0, 0x4c0ac0)
    u.emu_start(0x4c0d1c, 0, count=100)
    assert answers == [0xffffffff]
    for start, found in (HEAP + 0x100, True), (0, False):
        asked = []
        def urls(at, a, b, *_):
            asked.append((at, a, b if at == 0x4ac2e8 else bytes(u.mem_read(a, 12))))
            if at == 0x4ac2e8: w(a, start)
            return start if at == 0x4ac2e8 else HEAP + 0x200
        u = player(new)
        w, r, _, _, _, call = helpers(u)
        stub_calls(u, (0x4ac2e8, 0x4abd08), urls)
        want = start or HEAP + 0x200
        assert call(ps['web_redirect'], kept, body) == want == r(kept) and asked[0] == (0x4ac2e8, kept, body)
        assert [(at, text) for at, _, text in asked[1:]] == ([] if found else [(0x4abd08, b'none://none\0')])
