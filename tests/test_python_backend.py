#!/usr/bin/env python3
"""A6 — Python backend parity, class-level refusals, sandbox, and --backend auto."""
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


def run_on(tmp, src, backend, extra=None):
    p = os.path.join(tmp, 'p.cryo')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'python': '.py', 'node': '.js', 'go': '.go'}[backend]
    out = os.path.join(tmp, f'out_{backend}{ext}')
    cmd = [sys.executable, CRYOC, p, '--backend', backend, '-o', out,
           '--emit-only', '--no-banner', '--no-cache'] + (extra or [])
    c = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if c.returncode != 0:
        return ('compile_err', (c.stderr or c.stdout).strip())
    if backend == 'pyro':
        r = subprocess.run([VM, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif backend == 'python':
        r = subprocess.run([sys.executable, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    elif backend == 'node':
        if not shutil.which('node'):
            return ('skip', '')
        r = subprocess.run(['node', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    else:
        if not shutil.which('go'):
            return ('skip', '')
        r = subprocess.run(['go', 'run', out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    return (r.returncode, (r.stdout + r.stderr).replace('\r\n', '\n').strip())


print("[A6] Python backend (codegen_python.py) — parity + refusals + auto")

with tempfile.TemporaryDirectory() as tmp:
    # 1. Core parity corpus vs pyro and node with explicit expected values
    cases = [
        ("arith, trunc div/mod, round ties-away, -0.0",
         'print(-7 / 2); print(-7 % 2); print(round(-2.5)); print(round(2.5)); print(-1.0 * 0.0); print(0.0 - 0.0);\n',
         "-3\n-1\n-3\n3\n-0\n0", ('pyro', 'node', 'python')),
        ("int64 exact precision past 2^53",
         'int big = 9223372036854775807; print(big);\n',
         "9223372036854775807", ('pyro', 'python')),
        ("structs, impl methods, field mutation, nested & array mutation",
         'struct Item { int qty; }\n'
         'impl Item { fn add(int n) ={ this.qty += n; } }\n'
         'Item[] items = [Item { qty: 2 }, Item { qty: 5 }];\n'
         'items[0].add(3);\n'
         'items[1].qty = 9;\n'
         'print(items[0].qty); print(items[1].qty);\n',
         "5\n9", ('pyro', 'node', 'python')),
        ("enums (plain + data) + match + guards + ?",
         'enum Color { Red, Blue }\n'
         'enum Res { Ok(int), Err(string) }\n'
         'fn f(int x) -> Res ={ if (x < 0) { return Err("neg"); } return Ok(x * 3); }\n'
         'fn g(int x) -> Res ={ int v = f(x)?; return Ok(v + 1); }\n'
         'print(Color.Blue);\n'
         'Res a = g(4); match a { Ok(v) if v > 10 => { print(v); } _ => { print(0); } }\n'
         'Res b = g(-1); match b { Ok(v) => { print(v); } Err(e) => { print(e); } }\n',
         "1\n13\nneg", ('pyro', 'node', 'python')),
        ("closures, higher-order map/filter/reduce, comprehensions",
         'int[] xs = [1, 2, 3, 4, 5];\n'
         'int[] evens = [x * 10 for x in xs if x % 2 == 0];\n'
         'print(evens);\n'
         'int total = reduce(evens, (int a, int b) => a + b, 0);\n'
         'print(total);\n',
         "[20, 40]\n60", ('pyro', 'node', 'python')),
        ("strings, Unicode char len, byte_len, replace empty, pad, split, url_encode",
         'print(len("Ação"));\n'
         'print(byte_len("Ação"));\n'
         'print(char_len("Ação"));\n'
         'print(replace("abc", "", "-"));\n'
         'print(url_encode("a b/ç"));\n'
         'print(url_decode("a+b%20%C3%A7"));\n',
         "4\n6\n4\n-a-b-c-\na%20b%2F%C3%A7\na b ç", ('pyro', 'node', 'go', 'python')),
        ("try/catch/finally, throw, lazy assert",
         'try { assert(false, "bad"); } catch (string e) { print(e); } finally { print("fin"); }\n'
         'try { int? x = null; print(x!); } catch (string e) { print("unwrapped"); }\n',
         "[Cryo Assert] bad\nfin\nunwrapped", ('pyro', 'node', 'python')),
        ("module state + for/continue/break + switch",
         'int counter = 0;\n'
         'fn inc() ={ counter++; }\n'
         'for (int i = 0; i < 6; i++) { if (i == 2) { continue; } if (i == 5) { break; } inc(); }\n'
         'print(counter);\n'
         'switch (counter) { case 3: case 4: print("ok4"); default: print("other"); }\n',
         "4\nok4", ('pyro', 'node', 'python')),
    ]

    for label, src, expect, bes in cases:
        outputs = {}
        for be in bes:
            rc, out = run_on(tmp, src, be)
            if rc == 'skip':
                _skipped += 1
                continue
            outputs[be] = (rc, out)
        ok = all(rc == 0 and out == expect for rc, out in outputs.values())
        check(f"parity [{label}]", ok, repr(outputs))

    # 2. Safe-mode int64 overflow fails fast on Python backend
    rc, out = run_on(tmp, 'int a = 9223372036854775807; int b = a + 1; print(b);\n', 'python')
    check("python backend aborts fail-fast on int64 overflow",
          rc == 1 and '[Cryo Security] Overflow: integer addition' in out, f"rc={rc} out={out!r}")

    # 3. Sandbox blocks file/exec operations with canonical message
    rc, out = run_on(tmp, 'write_file("x.txt", "hi");\n', 'python', extra=['--sandbox'])
    check("python backend --sandbox blocks write_file with canonical message",
          rc == 1 and '[Cryo Security] Sandbox: write_file() blocked by sandbox policy' in out,
          f"rc={rc} out={out!r}")

    # 4. Class-level refusals (never Python NameError/SyntaxError)
    refusals = [
        ("concurrency (spawn/await)", 'fn f() -> int ={ return 1; } future<int> h = spawn f(); print(await h);\n', 'spawn'),
        ("HTTP server class (http_serve)", 'http_serve(8080, ".");\n', 'HTTP server'),
        ("LLM/agent class (llm)", 'string r = llm("gpt-4o-mini", "hi"); print(r);\n', 'LLM/agent'),
        ("foreign non-Python block (>Go)", 'import >Go<\n>Go( fmt.Println(1) )\n', 'foreign block'),
    ]
    for label, src, needle in refusals:
        rc, out = run_on(tmp, src, 'python')
        check(f"refuses by class: {label}",
              rc == 'compile_err' and needle.lower() in out.lower() and 'use --backend' in out.lower(),
              f"rc={rc} out={out!r}")

    # 5. --backend auto selects python for >Python(...) foreign block
    py_foreign = 'import >Python<\n>Python( print("from_py_block") )\n'
    pf = os.path.join(tmp, 'auto_py.cryo')
    with open(pf, 'w', encoding='utf-8') as f:
        f.write(py_foreign)
    ra = subprocess.run(
        [sys.executable, CRYOC, pf, '--backend', 'auto', '--run', '--no-banner', '--no-cache'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60,
    )
    check("--backend auto selects python for >Python(...) and runs it",
          ra.returncode == 0 and 'automatic backend: python' in ra.stdout and 'from_py_block' in ra.stdout,
          (ra.stdout + ra.stderr)[-300:])

    # 6. cryoc test --backend python
    tf = os.path.join(tmp, 'py_suite.cryo')
    with open(tf, 'w', encoding='utf-8') as f:
        f.write('test fn math_ok() ={ assert(2 + 2 == 4, "math"); }\n')
    rt = subprocess.run([sys.executable, CRYOC, 'test', tf, '--backend', 'python'],
                        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    check("cryoc test --backend python passes", rt.returncode == 0, (rt.stdout + rt.stderr)[-200:])

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
