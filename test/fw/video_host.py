"""q2video (patch/video.c) for this machine, beside host.py's fw.so: on the Q2 it is a program of its own
(tools/build.py compile_helper), so here it is a library of its own, built as host.py builds fw.so.

video.c compiles as it does for the Q2, without PEQ_HOST: it declares what it calls itself, glibc's
and alsa-lib's. Each of those calls but host.py's pure libc is a stub named fw_<name> (fw_open,
fw_snd_pcm_writei) that records the call and returns
0 or what a test's mock returns, so nothing reaches a file, socket or sound card here. main
is video_main and a static <name> is video__<name>, as in fw.so. Each stub's return type is video.c's
own declaration (gcc -aux-info), for conftest's strict mode.

A small harness runs it. fw_video_run(argc, argv) returns main's status. fw_video_writer() runs the
sound thread's body the same way. Once a test sets fw_video_stop, the next poll or usleep ends the run
with -1, so a run that would never end (a key lost, a mutant) fails the test instead of hanging it."""
import json
import re
import subprocess

import host

SOURCE = host.ROOT/'patch'/'video.c'
PURE = host.PURE
# The calls the harness answers first: each goes on to its stub, fw_<name>.
HARNESS = {'poll': 'fw_video_poll', 'usleep': 'fw_video_usleep'}
HARNESS_SOURCE = r'''
#include <setjmp.h>
int video_main(int, char **);
void *video__writer(void *);
static jmp_buf end_at;
static int running, status;
volatile int fw_video_stop;

static void end(int s) {
    status = s;
    longjmp(end_at, 1);
}
int fw_video_poll(void *fds, unsigned n, int ms) {
    if (fw_video_stop && running) end(-1);
    return (int)fw_poll((long)fds, n, ms, 0, 0, 0);
}
int fw_video_usleep(unsigned us) {
    if (fw_video_stop && running) end(-1);
    return (int)fw_usleep(us, 0, 0, 0, 0, 0);
}
int fw_video_run(int argc, char **argv) {
    running = 1;
    if (setjmp(end_at)) {
        running = 0;
        return status;
    }
    int s = video_main(argc, argv);
    running = 0;
    return s;
}
int fw_video_writer(void) {
    running = 1;
    if (setjmp(end_at)) {
        running = 0;
        return status;
    }
    video__writer(0);
    running = 0;
    return 0;
}
'''


flags = host.flags  # conftest.py's extra cc flags for fw.so: the same ones, so both libraries build alike


def declared(aux):
    """{name: C return type} for each function gcc's -aux-info lists as declared."""
    return {m[2]: m[1].strip() for m in re.finditer(r'extern (.*?)\b(\w+) \((?!\*)', aux)}  # signal's: void (*signal (


def build(out, extra=()):
    """out/q2video.so, with the stubs.json and sizes.json host.Fw reads beside it."""
    out.mkdir(parents=True, exist_ok=True)
    obj, aux = out/'video.o', out/'video.aux'
    subprocess.run(['cc', *host.FLAGS, *extra, '-aux-info', str(aux), '-c', str(SOURCE), '-o', str(obj)], check=True)
    rows = host.nm(obj)
    undefined = {r[-1] for r in rows if len(r) == 2 and r[0] == 'U'}
    local = [r[-1] for r in rows if len(r) == 3 and r[1] in 'tdbr' and re.fullmatch(r'[A-Za-z_]\w*', r[-1])]
    system = {'__stack_chk_fail', '_GLOBAL_OFFSET_TABLE_', *PURE}
    system |= {n for n in undefined if n.startswith(('__gcov', '__asan', '__ubsan', '__lsan'))}
    if [n for n in system if 'fork' in n or 'exec' in n]:  # gcov's __gcov_fork would start a real process
        raise RuntimeError(f'{SOURCE.name}: a process call reaches no stub: {sorted(system)}')
    calls = sorted(undefined - system)
    renames = [f for name in local for f in ('--redefine-sym', f'{name}=video__{name}', '--globalize-symbol', f'video__{name}')]
    renames += [f for name in calls for f in ('--redefine-sym', f'{name}={HARNESS.get(name, "fw_" + name)}')]
    subprocess.run(['objcopy', *renames, '--redefine-sym', 'main=video_main', str(obj)], check=True)
    stubs = [f'fw_{name}' for name in calls]
    (out/'fw_stubs.c').write_text(host.stubs_source(stubs, {}) + HARNESS_SOURCE)
    subprocess.run(['cc', '-O1', '-fPIC', '-w', '-c', str(out/'fw_stubs.c'), '-o', str(out/'fw_stubs.o')],
                   check=True)
    library = out/'q2video.so'
    # -Bsymbolic: video.c's own names (scale, swap, mono) bind to themselves, never to a namesake loaded first.
    subprocess.run(['cc', '-shared', '-Wl,-Bsymbolic', *extra, str(obj), str(out/'fw_stubs.o'), '-o', str(library)], check=True)
    types = declared(aux.read_text())
    (out/'stubs.json').write_text(json.dumps({f'fw_{name}': types.get(name) for name in calls}))
    sizes = {r[-1]: int(r[1], 16) for r in host.nm(library, '-S', '--defined-only') if len(r) == 4}
    (out/'sizes.json').write_text(json.dumps(sizes))
    return library
