#!/usr/bin/env python3
"""B4 (L-11) — Fixed-scale (10^4) decimal type over int64 with fail-fast overflow."""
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


def run_be(tmp, src, be):
    p = os.path.join(tmp, 'dec.cryo')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py'}[be]
    out = os.path.join(tmp, f'dec_{be}{ext}')
    c = subprocess.run([sys.executable, CRYOC, p, '--backend', be, '-o', out,
                        '--emit-only', '--no-banner', '--no-cache'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if c.returncode != 0:
        return ('compile_err', (c.stderr or c.stdout).strip())
    if be == 'pyro':
        r = subprocess.run([VM, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif be == 'python':
        r = subprocess.run([sys.executable, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif be == 'node':
        if not shutil.which('node'):
            return ('skip', '')
        r = subprocess.run(['node', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    else:
        if not shutil.which('go'):
            return ('skip', '')
        r = subprocess.run(['go', 'run', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    return (r.returncode, (r.stdout + r.stderr).replace('\r\n', '\n').strip())


print("[B4 / L-11] Fixed-scale decimal (10^4 over int64) + rounding parity + overflow")

src = r'''
// 1. Classic floating-point bug eliminated: 0.1 + 0.2 == 0.3
decimal a = dec("0.1");
decimal b = dec("0.2");
decimal c = dec_add(a, b);
print(c == dec("0.3"));
print(dec_to_string(c, 2));

// 2. ERP money math: price * qty, tax, discounts, negative credit notes
decimal price = dec("19.99");
decimal qty = dec("3");
decimal subtotal = dec_mul(price, qty);
decimal tax = dec_mul(subtotal, dec("0.18"));
decimal total = dec_add(subtotal, tax);
print(dec_to_string(subtotal, 2));
print(dec_to_string(tax, 4));
print(dec_to_string(total, 2));

// 3. Division with half-away-from-zero (positive & negative)
print(dec_to_string(dec_div(dec("1"), dec("3")), 4));
print(dec_to_string(dec_div(dec("-1"), dec("3")), 4));
print(dec_to_string(dec_div(dec("2"), dec("3")), 4));
print(dec_to_string(dec_div(dec("-2"), dec("3")), 4));

// 4. Rounding: half-away-from-zero (dec_round) vs half-to-even (dec_round_even)
print(dec_to_string(dec_round(dec("2.5"), 0), 0));
print(dec_to_string(dec_round(dec("-2.5"), 0), 0));
print(dec_to_string(dec_round(dec("1.005"), 2), 2));
print(dec_to_string(dec_round(dec("-1.005"), 2), 2));

print(dec_to_string(dec_round_even(dec("2.5"), 0), 0));
print(dec_to_string(dec_round_even(dec("3.5"), 0), 0));
print(dec_to_string(dec_round_even(dec("-2.5"), 0), 0));
print(dec_to_string(dec_round_even(dec("-3.5"), 0), 0));

// 5. Negative small values & invalid parsing
print(dec_to_string(dec("-0.05"), 2));
print(dec_parse("abc") == null);
try {
    decimal bad = dec("12.3.4");
    print(bad);
} catch (string e) {
    print("caught:" + e);
}
'''

expected = "\n".join([
    "true",
    "0.30",
    "59.97",
    "10.7946",
    "70.76",
    "0.3333",
    "-0.3333",
    "0.6667",
    "-0.6667",
    "3",
    "-3",
    "1.01",
    "-1.01",
    "2",
    "4",
    "-2",
    "-4",
    "-0.05",
    "true",
    "caught:[Cryo Decimal] invalid decimal literal: 12.3.4",
])

with tempfile.TemporaryDirectory() as tmp:
    for be in ('pyro', 'go', 'node', 'python'):
        rc, got = run_be(tmp, src, be)
        if rc == 'skip':
            _skipped += 1
            continue
        check(f"B4 decimal arithmetic, rounding (pos & neg), and formatting on {be}",
              rc == 0 and got == expected, f"rc={rc}\ngot:\n{got}")

    # Fail-fast overflow check on 64-bit engines (pyro, go, python)
    ov_src = 'decimal big = dec("922337203685477.5807"); decimal r = dec_add(big, dec("0.0001")); print(r);\n'
    for be in ('pyro', 'go', 'python'):
        rc, out = run_be(tmp, ov_src, be)
        if rc == 'skip':
            _skipped += 1
            continue
        check(f"B4 decimal overflow fails fast on {be}",
              rc != 0 and 'Overflow' in out, f"rc={rc} out={out!r}")

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
