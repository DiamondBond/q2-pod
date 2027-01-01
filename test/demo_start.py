#!/usr/bin/env python3
"""The built demo's start, run by test/hci_emu.py's Emu: the rootfs's own ld.so loads it with its libraries, runs the code each library
has for its load, and must come to demo's first instruction. A library that crashes before that leaves a Q2 that restarts over and over.
demo's own code needs the hardware and isn't checked. Usage: test/demo_start.py BUILD_DIR"""
import multiprocessing, pathlib, signal, struct, subprocess, sys, tempfile
import hci_emu

DEMO = 'release/bin/demo'
LIMIT = 120  # seconds; 4 is usual


class Emu(hci_emu.Emu):
    def __init__(self, *args, **kw):
        self.libraries = {}  # name: its first byte's address, and its length
        super().__init__(*args, **kw)

    def load_elf(self, b, base=0):
        top = super().load_elf(b, base)
        if base: self.libraries['ld-2.28.so'] = base, top - base  # ld.so itself, which nothing maps
        return top

    def _mmap(self, addr, length, prot, flags, fd, off):
        at = super()._mmap(addr, length, prot, flags, fd, off)
        path = (self.fds.get(fd) or {}).get('path')
        if path: self.libraries.setdefault(pathlib.PurePath(path.decode()).name, (at, length))  # the first is of the whole library
        return at

    def place(self, pc):
        """An address as its library and the offset in it, as objdump shows it."""
        return next((f'{name}+{pc - at:#x}' for name, (at, length) in self.libraries.items() if at <= pc < at + length), 'no library')


def started(e):
    """Stops the emulator as an exit does."""
    e.exited = 'started'
    e.u.emu_stop()
    e.switching = True


def start(root, work):
    """Runs demo up to its first instruction, or fails with why it never comes there."""
    signal.alarm(LIMIT)
    e = Emu(root/DEMO, root, work, argv=('demo',))
    e.quantum = 10**8  # one thread: a stop inside a lock left it waiting for itself
    e.watch_fn(struct.unpack_from('<I', (root/DEMO).read_bytes(), 24)[0], started)
    try:
        end = e.run()
    except RuntimeError as crash:
        end = f'{crash}, in {e.place(e.u.reg_read(hci_emu.UC_MIPS_REG_PC))}'
    if end != 'started': sys.exit(f'FAIL demo never started: {f"exit {end}" if isinstance(end, int) else end}')
    print(f'demo starts, with {len(e.libraries)} libraries, ld.so included')


def main():
    if len(sys.argv) != 2:
        print(__doc__); return 2
    with tempfile.TemporaryDirectory(prefix='q2-start-') as scratch:
        work = pathlib.Path(scratch)
        subprocess.run(['unsquashfs', '-no-progress', '-d', work/'root', pathlib.Path(sys.argv[1])/'rootfs.squashfs', 'lib', 'usr/lib', DEMO],
                       check=True, stdout=subprocess.DEVNULL)
        run = multiprocessing.Process(target=start, args=(work/'root', work))  # a broken library can hang the emulator, or end it
        run.start(); run.join()
    if run.exitcode < 0:
        end = signal.Signals(-run.exitcode)
        print('FAIL demo never started:', f'no end in {LIMIT} s' if end == signal.SIGALRM else f'the emulator ended with {end.name}')
    return int(run.exitcode != 0)


if __name__ == '__main__':
    sys.exit(main())
