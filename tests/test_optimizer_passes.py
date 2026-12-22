#!/usr/bin/env python3
"""A4 — Optimizer --opt-report and new passes (copy-prop, local CSE, guarded LICM)."""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')
EXE = '.exe' if sys.platform == 'win32' else ''
VM = os.path.join(ROOT, 'Pyro', 'vm', 'pyrovm_go' + EXE)

_passed = _failed = _skipped = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


def run_prog(tmp, src, backend, no_opt=False):
    p = os.path.join(tmp, 'p.cryo')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js'}[backend]
    out = os.path.join(tmp, f'p_{backend}_{int(no_opt)}{ext}')
    cmd = [sys.executable, CRYOC, p, '--backend', backend, '-o', out,
           '--emit-only', '--no-banner', '--no-cache']
    if no_opt:
        cmd.append('--no-opt')
    rc = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if rc.returncode != 0:
        return f"<compile err: {(rc.stderr or rc.stdout)[-180:]}>"
    if backend == 'pyro':
        r = subprocess.run([VM, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif backend == 'node':
        if not shutil.which('node'):
            return None
        r = subprocess.run(['node', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    else:
        if not shutil.which('go'):
            return None
        r = subprocess.run(['go', 'run', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    return r.stdout.replace('\r\n', '\n').strip() if r.returncode == 0 else f"<rc={r.returncode}: {r.stderr}>"


print("[A4] --opt-report + copy-prop + CSE + guarded LICM")

with tempfile.TemporaryDirectory() as tmp:
    # 1. --opt-report lists folded, inlined, propagated, CSE, LICM and dead-local with line numbers
    report_src = '''fn dbl(int v) -> int ={
    return v * 2;
}
fn work(int x, int y, int n) -> int ={
    int copy_x = x;
    int folded = 10 + 20;
    int unused_val = 999;
    int t1 = copy_x * 3 + y;
    int t2 = (copy_x * 3 + y) + t1 + folded;
    int s = 0;
    int i = 0;
    while (i < n) {
        int inv = x * 5 + y * 7;
        s = s + inv + i;
        i = i + 1;
    }
    return s + t2 + dbl(y);
}
print(work(4, 5, 3));
'''
    p_rep = os.path.join(tmp, 'rep.cryo')
    with open(p_rep, 'w', encoding='utf-8') as f:
        f.write(report_src)
    r_rep = subprocess.run(
        [sys.executable, CRYOC, p_rep, '--backend', 'pyro', '-o', os.path.join(tmp, 'rep.pyro'),
         '--emit-only', '--no-banner', '--opt-report'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
    )
    out_rep = r_rep.stdout
    check("--opt-report exits 0 and prints header", r_rep.returncode == 0 and '[opt-report]' in out_rep, out_rep[:200])
    check("--opt-report records const-fold with line number", '[const-fold' in out_rep and 'line 6' in out_rep, out_rep)
    check("--opt-report records copy-prop", '[copy-prop' in out_rep, out_rep)
    check("--opt-report records dead-local removal", '[dead-local' in out_rep and 'unused_val' in out_rep, out_rep)
    check("--opt-report records inline", '[inline' in out_rep and 'dbl' in out_rep, out_rep)
    check("--opt-report records cse", '[cse' in out_rep, out_rep)
    check("--opt-report records licm", '[licm' in out_rep and 'inv' in out_rep, out_rep)

    # 2. Parity: optimized == unoptimized across pyro, go, node with expected exact output
    # t1=17, t2=17+17+30=64, inv=55, s=55+56+57=168, dbl(5)=10 => 168+64+10 = 242
    exp = '242'
    for be in ('pyro', 'go', 'node'):
        o_opt = run_prog(tmp, report_src, be, no_opt=False)
        o_no = run_prog(tmp, report_src, be, no_opt=True)
        if o_opt is None:
            _skipped += 1
            continue
        check(f"work() optimized == unoptimized == {exp} on {be}",
              o_opt == exp and o_no == exp, f"opt={o_opt!r} no_opt={o_no!r}")

    # 3. Critical safety test: 0-iteration loop with overflowing invariant MUST NOT trap!
    zero_iter_src = '''fn safe_zero(int n, int big) -> int ={
    int s = 0;
    int i = 0;
    while (i < n) {
        int boom = big + 1;
        s = s + boom;
        i = i + 1;
    }
    return s;
}
print(safe_zero(0, 9223372036854775807));
'''
    for be in ('pyro', 'go'):
        o_opt = run_prog(tmp, zero_iter_src, be, no_opt=False)
        if o_opt is None:
            _skipped += 1
            continue
        check(f"LICM guarded preheader does NOT trap on 0-iteration loop ({be})",
              o_opt == '0', f"got={o_opt!r}")

    # 4. CSE invalidation when a variable is reassigned
    cse_mut_src = '''fn mut_cse(int a) -> int ={
    int x = a + 1;
    a = a + 10;
    int y = a + 1;
    return x * 100 + y;
}
print(mut_cse(5));
'''
    for be in ('pyro', 'go', 'node'):
        o_opt = run_prog(tmp, cse_mut_src, be, no_opt=False)
        if o_opt is None:
            _skipped += 1
            continue
        check(f"CSE respects variable reassignment ({be}) == 616",
              o_opt == '616', f"got={o_opt!r}")

    # 5. For-loop LICM parity
    for_licm_src = '''fn sum_for(int n, int k) -> int ={
    int total = 0;
    for (int i = 0; i < n; i++) {
        int stride = k * 4 + 1;
        total = total + stride + i;
    }
    return total;
}
print(sum_for(5, 3));
print(sum_for(0, 3));
'''
    for be in ('pyro', 'go', 'node'):
        o_opt = run_prog(tmp, for_licm_src, be, no_opt=False)
        if o_opt is None:
            _skipped += 1
            continue
        check(f"for-loop LICM parity ({be}) == 75/0",
              o_opt == '75\n0', f"got={o_opt!r}")

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
