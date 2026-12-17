#!/usr/bin/env python3
"""B2 (L-04) & B3 (L-03) — Crypto (NIST/RFC 4231 vectors) + append_file (UTF-8 & sandbox)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')
EXE = '.exe' if sys.platform == 'win32' else ''
VM_GO = os.path.join(ROOT, 'Pyro', 'vm', 'pyrovm_go' + EXE)
VM_CS = os.path.join(ROOT, 'build', 'pyrovm_cs' + EXE)

_passed = _failed = _skipped = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


def run_be(tmp, src, be, extra=None):
    p = os.path.join(tmp, 'prog.cryo')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py'}[be]
    out = os.path.join(tmp, f'prog_{be}{ext}')
    c = subprocess.run([sys.executable, CRYOC, p, '--backend', be, '-o', out,
                        '--emit-only', '--no-banner', '--no-cache'] + (extra or []),
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if c.returncode != 0:
        return ('compile_err', (c.stderr or c.stdout).strip())
    if be == 'pyro':
        r = subprocess.run([VM_GO, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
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


print("[B2 / L-04 & B3 / L-03] SHA-256 (NIST), HMAC-SHA256 (RFC 4231), random_token, constant_time_eq, append_file")

# 1. Official NIST FIPS 180-4 & RFC 4231 vectors + constant_time_eq
crypto_src = r'''
// NIST FIPS 180-4 SHA-256 vectors
print(sha256(""));
print(sha256("abc"));
print(sha256("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"));
// RFC 4231 Test Case 2 (key = "Jefe", data = "what do ya want for nothing?")
print(hmac_sha256("Jefe", "what do ya want for nothing?"));
// HMAC with key > 64 bytes (exercises key-hashing branch in RFC 2104)
string long_key = repeat("k", 80);
print(hmac_sha256(long_key, "hello world"));
// constant_time_eq
print(constant_time_eq("secret-123", "secret-123"));
print(constant_time_eq("secret-123", "secret-124"));
print(constant_time_eq("short", "longer"));
print(constant_time_eq("", ""));
'''

import hashlib, hmac
exp_long_hmac = hmac.new(b'k' * 80, b'hello world', hashlib.sha256).hexdigest()
exp_crypto = "\n".join([
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
    "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843",
    exp_long_hmac,
    "true",
    "false",
    "false",
    "true",
])

with tempfile.TemporaryDirectory() as tmp:
    for be in ('pyro', 'go', 'node', 'python'):
        rc, got = run_be(tmp, crypto_src, be)
        if rc == 'skip':
            _skipped += 1
            continue
        check(f"B2 NIST/RFC4231 + constant_time_eq on {be}", rc == 0 and got == exp_crypto,
              f"rc={rc}\ngot:\n{got}")

    # Also verify C# Pyro VM on the compiled .pyro bytecode
    pyro_file = os.path.join(tmp, 'prog_pyro.pyro')
    if os.path.isfile(VM_CS) and os.path.isfile(pyro_file):
        r_cs = subprocess.run([VM_CS, pyro_file], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
        got_cs = r_cs.stdout.replace('\r\n', '\n').strip()
        check("B2 NIST/RFC4231 on C# Pyro VM (pyrovm_cs)", r_cs.returncode == 0 and got_cs == exp_crypto, got_cs)

    # 2. random_token(n): hex format, length 2*n, uniqueness, n<=0 => ""
    tok_src = '''
string t1 = random_token(16);
string t2 = random_token(16);
string t0 = random_token(0);
print(t1);
print(t2);
print(len(t0));
print(t1 != t2);
'''
    hex32 = re.compile(r'^[0-9a-f]{32}$')
    for be in ('pyro', 'go', 'node', 'python'):
        rc, got = run_be(tmp, tok_src, be)
        if rc == 'skip':
            _skipped += 1
            continue
        ls = got.splitlines()
        ok = (rc == 0 and len(ls) == 4 and bool(hex32.match(ls[0]))
              and bool(hex32.match(ls[1])) and ls[2] == '0' and ls[3] == 'true')
        check(f"B2 random_token(16) returns unique 32-hex CSPRNG tokens on {be}", ok, repr(ls))

    # 3. B3 (L-03): append_file with UTF-8 accented path on Windows + sandbox refusal
    for be in ('pyro', 'go', 'node', 'python'):
        sub = os.path.join(tmp, f'app_{be}')
        os.makedirs(sub, exist_ok=True)
        fname = 'Relatório_Ação.txt'
        fpath = os.path.join(sub, fname).replace('\\', '/')
        asrc = f'''
bool a = append_file("{fpath}", "linha1\\n");
bool b = append_file("{fpath}", "ação2\\n");
print(a);
print(b);
print(read_file("{fpath}"));
'''
        rc, got = run_be(tmp, asrc, be)
        if rc == 'skip':
            _skipped += 1
            continue
        on_disk = os.listdir(sub)
        check(f"B3 append_file creates, appends, and preserves UTF-8 filename on {be}",
              rc == 0 and got == "true\ntrue\nlinha1\nação2" and fname in on_disk,
              f"rc={rc} got={got!r} disk={on_disk!r}")

        # Sandbox blocks append_file() with canonical message
        rc_sb, out_sb = run_be(tmp, f'append_file("{fpath}", "blocked");\n', be, extra=['--sandbox'])
        check(f"B3 --sandbox blocks append_file() on {be}",
              rc_sb == 1 and '[Cryo Security] Sandbox: append_file() blocked by sandbox policy' in out_sb,
              f"rc={rc_sb} out={out_sb!r}")

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
