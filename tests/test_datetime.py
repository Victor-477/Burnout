#!/usr/bin/env python3
"""B1 (L-12) — Calendar date/time desugarings across pyro, go, node, and python."""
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
    p = os.path.join(tmp, 'dt.cryo')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py'}[be]
    out = os.path.join(tmp, f'dt_{be}{ext}')
    c = subprocess.run([sys.executable, CRYOC, p, '--backend', be, '-o', out,
                        '--emit-only', '--no-banner', '--no-cache'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if c.returncode != 0:
        return f"<compile err: {(c.stderr or c.stdout)[-200:]}>"
    if be == 'pyro':
        r = subprocess.run([VM, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif be == 'python':
        r = subprocess.run([sys.executable, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif be == 'node':
        if not shutil.which('node'):
            return None
        r = subprocess.run(['node', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    else:
        if not shutil.which('go'):
            return None
        r = subprocess.run(['go', 'run', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    return r.stdout.replace('\r\n', '\n').strip() if r.returncode == 0 else f"<rc={r.returncode}: {r.stderr}>"


print("[B1 / L-12] Calendar date & time (desugared, 0 native IDs)")

src = r'''
// 1. Epoch 0 in UTC (1970-01-01 Thursday = 4) and UTC-3 (1969-12-31 Wednesday = 3)
print(format_datetime(0, 0, "%Y-%m-%dT%H:%M:%S%z"));
print(format_datetime(0, -180, "%Y-%m-%d %H:%M:%S %z"));
print(day_of_week(0, 0));
print(day_of_week(0, -180));

// 2. Leap year 2024-02-29 + non-leap 2026 + round-trip ms_from_date <-> date_from_ms
int leap = ms_from_date(2024, 2, 29, 23, 30, 15, -180);
print(format_datetime(leap, -180, "%Y-%m-%dT%H:%M:%S%z"));
print(format_datetime(leap, 0, "%Y-%m-%dT%H:%M:%S%z"));
print(day_of_week(leap, -180));

// 3. parse_datetime with Z, -03:00, +05:30, date-only, and invalid Feb 30
int? p1 = parse_datetime("2026-10-30T14:25:00-03:00");
print(format_datetime(p1!, 0, "%Y-%m-%dT%H:%M:%S%z"));
int? p2 = parse_datetime("2026-10-30T17:25:00Z");
print(p1! == p2!);
int? p_bad = parse_datetime("2026-02-30");
print(p_bad == null);
int? p_bad2 = parse_datetime("not-a-date");
print(p_bad2 == null);

// 4. days_between across leap year and negative difference
int d1 = ms_from_date(2024, 2, 28, 12, 0, 0, 0);
int d2 = ms_from_date(2024, 3, 1, 12, 0, 0, 0);
print(days_between(d1, d2, 0));
print(days_between(d2, d1, 0));
'''

expected = "\n".join([
    "1970-01-01T00:00:00Z",
    "1969-12-31 21:00:00 -03:00",
    "4",
    "3",
    "2024-02-29T23:30:15-03:00",
    "2024-03-01T02:30:15Z",
    "4",
    "2026-10-30T17:25:00Z",
    "true",
    "true",
    "true",
    "2",
    "-2",
])

with tempfile.TemporaryDirectory() as tmp:
    for be in ('pyro', 'go', 'node', 'python'):
        got = run_be(tmp, src, be)
        if got is None:
            _skipped += 1
            continue
        check(f"B1 calendar date/time matches expected on {be}", got == expected,
              f"expected:\n{expected}\ngot:\n{got}")

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
