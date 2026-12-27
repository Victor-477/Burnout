import glob, os, subprocess, sys
root = os.path.abspath('w'); V = os.path.join(root, 'Pyro', 'vm'); R = os.path.join(root, 'Burnout', 'runtime')
sys.path[:0] = [os.path.join(root, 'Burnout'), os.path.join(root, 'Cryo')]
import pyro, compiler
CASES = {
 'native': 'print("a"); try { print(base64url_decode("**")); } catch (string e) { print("E " + e); } print("fim");',
 'index': 'print("a"); int[] z = [1]; try { print(z[5]); } catch (string e) { print("F " + e); } print("fim");',
 'infn': 'fn int f(int[] z) { return z[5]; } print("a"); int[] z = [1]; try { print(f(z)); } catch (string e) { print("F " + e); } print("fim");',
 'throw': 'print("a"); try { throw("x"); } catch (string e) { print("G " + e); } print("fim");',
}
PRE = '#include <setjmp.h>\n#undef setjmp\n#define setjmp(e) _setjmp((e), NULL)\n'
open('nullframe.h', 'w').write('#include <stddef.h>\n' + PRE)
out = [subprocess.run(['gcc', '--version'], capture_output=True, text=True).stdout.split('\n')[0]]
def sh(cmd):
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    return r
for fix in ('', 'null'):
    inc = ['-include', os.path.abspath('nullframe.h')] if fix else []
    for o in ('-O0', '-O2'):
        b = sh(['gcc', o, *inc, '-o', 'vm.exe', V + '/main.c', V + '/pyro_runtime.c', '-lm', '-lws2_32'])
        if b.returncode: out.append('build ' + b.stderr[-600:])
        for n, src in CASES.items():
            open(n + '.cryo', 'w').write(src)
            for kind in ('vm', 'aot', 'cb'):
                try:
                    if kind == 'cb':
                        if n == 'native': continue
                        c = compiler.compile_source(src, 'c', safe=True); open('x.c', 'w', encoding='utf-8').write(c)
                        b = sh(['gcc', o, *inc, '-I', R, '-o', 'x.exe', 'x.c', R + '/cryo_runtime.c', '-lm', '-lws2_32', '-lwinhttp'])
                    else:
                        d = compiler.compile_source(src, 'pyro', safe=True); open('x.pyro', 'wb').write(d)
                        if kind == 'aot':
                            open('x.c', 'w', encoding='utf-8').write(pyro.emit_c('x.pyro'))
                            b = sh(['gcc', o, *inc, '-I', V, '-o', 'x.exe', 'x.c', V + '/pyro_runtime.c', '-lm', '-lws2_32'])
                    if kind != 'vm' and b.returncode: out.append(f'{kind} {n} build ' + b.stderr[-300:]); continue
                    r = sh(['./vm.exe', 'x.pyro'] if kind == 'vm' else ['./x.exe'])
                    out.append(f'{fix or "asis"} {o} {kind} {n} rc={r.returncode & 0xffffffff:#x} {r.stdout.split()!r} {r.stderr[-150:]!r}')
                except BaseException as e: out.append(f'{kind} {n} {e!r}'[:300])
m = '\n'.join(out).replace('%', '%25').replace('\r', '').replace('\n', '%0A')
print('::error title=probe::' + m)
