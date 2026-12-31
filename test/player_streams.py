"""hciplayer's stream lookup for test/build.py: the open function of each entry open_stream_full finds for an address, in turn."""
import struct
from unicorn import UC_HOOK_CODE
from unicorn.mips_const import UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_PC, UC_MIPS_REG_RA, UC_MIPS_REG_S1, UC_MIPS_REG_SP, UC_MIPS_REG_V0
from mips import machine

LOOKUP, FOUND, NEXT, NONE = 0x4a5a80, 0x4a5bb0, 0x4a5b94, 0x4a5ba4  # open_stream_full: an entry in $s1 knows the scheme; the next one; no more
STRSTR, STRLEN, STRNCMP = 0xadc3d0, 0xadc690, 0xadc470


def opens(image, url):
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
