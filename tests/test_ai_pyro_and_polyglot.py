#!/usr/bin/env python3
# ============================================================
#  Phase 18.2–18.4 — AI .pyro Operations, Natives 78-80,
#                    Polyglot Bridge & Host Bindings (bindgen)
# ============================================================
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        try:
            _s.reconfigure(encoding='utf-8')
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')

sys.path.insert(0, os.path.join(ROOT, 'Cryo'))
sys.path.insert(0, os.path.join(ROOT, 'Burnout'))

import build_native_cli as _builder

_passed = 0
_failed = 0


def check(desc, cond, detail=""):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {desc}")
    else:
        _failed += 1
        print(f"  FAIL {desc}" + (f" :: {detail}" if detail else ""))


def run_cryo(src_path: str, backend: str = 'pyro', extra_args=None):
    cmd = [sys.executable, CRYOC, src_path, '--backend', backend, '--run']
    if extra_args:
        cmd.extend(extra_args)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=60)
    raw = (r.stdout or '').replace('\r\n', '\n')
    err = (r.stderr or '').replace('\r\n', '\n')
    marker = '── Running'
    if marker in raw:
        idx = raw.find(marker)
        nl = raw.find('\n', idx)
        out = raw[nl + 1:] if nl >= 0 else ''
    else:
        out = raw
    return r.returncode, out, err


def no_toolchain_env():
    env = {'PATH': ''}
    for k in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'HOME'):
        if k in os.environ:
            env[k] = os.environ[k]
    return env


tmp = tempfile.mkdtemp(prefix='cryo_p18_')
try:
    # Ensure native CLI is fresh
    native_exe = _builder.build_native_cli()

    # Build two sample .pyro artifacts: a pure math library and a privileged writer
    pure_cryo = os.path.join(tmp, 'pure_math.cryo')
    pure_pyro = os.path.join(tmp, 'pure_math.pyro')
    with open(pure_cryo, 'w', encoding='utf-8') as f:
        f.write(
            'pub fn add(int a, int b) -> int ={\n'
            '    return a + b;\n'
            '}\n'
            'pub fn greet(string who) -> string ={\n'
            '    print("log:" + who);\n'
            '    return "Ola, " + who + "!";\n'
            '}\n'
            'string[] a = args();\n'
            'print("entry:" + (len(a) > 0 ? a[0] : "none"));\n'
        )
    r = subprocess.run([sys.executable, CRYOC, pure_cryo, '--backend', 'pyro', '-o', pure_pyro],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    check("compile pure_math.pyro", r.returncode == 0 and os.path.isfile(pure_pyro), r.stderr)

    priv_cryo = os.path.join(tmp, 'priv_writer.cryo')
    priv_pyro = os.path.join(tmp, 'priv_writer.pyro')
    priv_out = os.path.join(tmp, 'should_not_write.txt').replace('\\', '/')
    with open(priv_cryo, 'w', encoding='utf-8') as f:
        f.write(
            'pub fn try_write(string msg) -> bool ={\n'
            f'    return write_file("{priv_out}", msg);\n'
            '}\n'
            f'write_file("{priv_out}", "hello");\n'
        )
    r = subprocess.run([sys.executable, CRYOC, priv_cryo, '--backend', 'pyro', '-o', priv_pyro],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    check("compile priv_writer.pyro", r.returncode == 0 and os.path.isfile(priv_pyro), r.stderr)

    boom_cryo = os.path.join(tmp, 'boom.cryo')
    boom_pyro = os.path.join(tmp, 'boom.pyro')
    with open(boom_cryo, 'w', encoding='utf-8') as f:
        f.write('print("before");\nthrow("boom-err");\n')
    r = subprocess.run([sys.executable, CRYOC, boom_cryo, '--backend', 'pyro', '-o', boom_pyro],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    check("compile boom.pyro", r.returncode == 0 and os.path.isfile(boom_pyro), r.stderr)

    pure_lit = pure_pyro.replace('\\', '/')
    priv_lit = priv_pyro.replace('\\', '/')
    boom_lit = boom_pyro.replace('\\', '/')

    # ── 1. Natives 78 & 79: pyro_run_capture & pyro_call ─────
    print("[18.2] pyro_run_capture & pyro_call")
    driver_cap = os.path.join(tmp, 'driver_cap.cryo')
    with open(driver_cap, 'w', encoding='utf-8') as f:
        f.write(
            f'map<string, any> r1 = pyro_run_capture("{pure_lit}", ["hi"], true);\n'
            'print(to_string(r1["ok"]) + "|" + to_string(r1["exit_code"]) + "|" + trim(r1["stdout"]));\n'
            f'map<string, any> r2 = pyro_run_capture("{boom_lit}", [], true);\n'
            'print(to_string(r2["ok"]) + "|" + to_string(r2["exit_code"]) + "|" + trim(r2["stdout"]) + "|" + to_string(contains(r2["error"], "boom-err")));\n'
            f'map<string, any> r3 = pyro_run_capture("{priv_lit}", [], true);\n'
            'print(to_string(r3["ok"]) + "|" + to_string(contains(r3["error"], "Sandbox")));\n'
            f'map<string, any> c1 = pyro_call("{pure_lit}", "add", [17, 25], true);\n'
            'print(to_string(c1["ok"]) + "|" + to_string(c1["result"]));\n'
            f'map<string, any> c2 = pyro_call("{pure_lit}", "greet", ["Cryo"], true);\n'
            'print(to_string(c2["ok"]) + "|" + to_string(c2["result"]) + "|" + trim(c2["stdout"]));\n'
            f'map<string, any> c3 = pyro_call("{pure_lit}", "add", [1], true);\n'
            'print(to_string(c3["ok"]) + "|" + to_string(contains(c3["error"], "expects 2")));\n'
            f'map<string, any> c4 = pyro_call("{priv_lit}", "try_write", ["x"], true);\n'
            'print(to_string(c4["ok"]) + "|" + to_string(contains(c4["error"], "Sandbox")));\n'
        )
    rc, out, err = run_cryo(driver_cap, backend='pyro')
    expected_cap = (
        "true|0|entry:hi\n"
        "false|1|before|true\n"
        "false|true\n"
        "true|42\n"
        "true|Ola, Cryo!|log:Cryo\n"
        "false|true\n"
        "false|true\n"
    )
    check("pyro_run_capture & pyro_call (Go VM)", rc == 0 and out == expected_cap,
          f"rc={rc} out={out!r} expected={expected_cap!r} err={err!r}")
    check("forced sandbox prevented write_file side effect", not os.path.exists(priv_out))

    # Refusal in compiled backends
    ref_78 = os.path.join(tmp, 'ref78.cryo')
    ref_79 = os.path.join(tmp, 'ref79.cryo')
    with open(ref_78, 'w', encoding='utf-8') as f:
        f.write('print(pyro_run_capture("a.pyro", [], true));\n')
    with open(ref_79, 'w', encoding='utf-8') as f:
        f.write('print(pyro_call("a.pyro", "f", [], true));\n')
    for be in ('go', 'node', 'python'):
        r78 = subprocess.run([sys.executable, CRYOC, ref_78, '--backend', be],
                             capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        r79 = subprocess.run([sys.executable, CRYOC, ref_79, '--backend', be],
                             capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        check(f"pyro_run_capture refused on [{be}]", r78.returncode != 0 and 'use --backend pyro' in (r78.stdout + r78.stderr))
        check(f"pyro_call refused on [{be}]", r79.returncode != 0 and 'use --backend pyro' in (r79.stdout + r79.stderr))

    # C# VM parity for pyro_run_capture & pyro_call
    cs_dll = os.path.join(ROOT, 'build', 'pyrovm_cs.dll')
    if os.path.isfile(cs_dll) and shutil.which('dotnet'):
        cs_drv = os.path.join(tmp, 'cs_drv.cryo')
        cs_pyro = os.path.join(tmp, 'cs_drv.pyro')
        with open(cs_drv, 'w', encoding='utf-8') as f:
            f.write(
                f'map<string, any> r1 = pyro_run_capture("{pure_lit}", ["cs"], true);\n'
                f'map<string, any> c1 = pyro_call("{pure_lit}", "add", [20, 22], true);\n'
                'print(trim(r1["stdout"]) + "|" + to_string(c1["result"]));\n'
            )
        rc_c = subprocess.run([sys.executable, CRYOC, cs_drv, '--backend', 'pyro', '-o', cs_pyro],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30).returncode
        r_cs = subprocess.run(['dotnet', cs_dll, cs_pyro], capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        cs_out = (r_cs.stdout or '').replace('\r\n', '\n')
        check("C# VM executes pyro_run_capture & pyro_call",
              rc_c == 0 and r_cs.returncode == 0 and cs_out == "entry:cs|42\n",
              f"rc={r_cs.returncode} out={cs_out!r} err={r_cs.stderr!r}")

    # ── 2. Cryo/lib/pyro_ai.cryo (AI introspection, audit, tools, safe_call) ──
    print("[18.3] Cryo/lib/pyro_ai.cryo library")
    ai_lib_lit = os.path.join(ROOT, 'Cryo', 'lib', 'pyro_ai.cryo').replace('\\', '/')
    ai_drv = os.path.join(tmp, 'ai_drv.cryo')
    with open(ai_drv, 'w', encoding='utf-8') as f:
        f.write(
            f'import "{ai_lib_lit}"\n'
            f'map<string, any> info_p = pyro_inspect("{pure_lit}");\n'
            f'map<string, any> aud_p  = pyro_audit("{pure_lit}");\n'
            f'map<string, any> aud_w  = pyro_audit("{priv_lit}");\n'
            f'string man              = pyro_ai_manifest("{pure_lit}");\n'
            f'string tools            = pyro_to_tools_json("{pure_lit}");\n'
            f'map<string, any> sc     = pyro_ai_safe_call("{pure_lit}", "add", [100, 23]);\n'
            'print(to_string(info_p["valid"]) + "|" + to_string(aud_p["risk_level"]) + "|" + to_string(aud_p["safe_unsandboxed"]));\n'
            'print(to_string(aud_w["risk_level"]) + "|" + join(aud_w["capabilities"], ","));\n'
            'print(man);\n'
            'print(tools);\n'
            'print(to_string(sc["ok"]) + "|" + to_string(sc["result"]) + "|" + to_string(sc["audit_risk"]));\n'
        )
    rc, out, err = run_cryo(ai_drv, backend='pyro')
    lines = out.strip().split('\n') if out.strip() else []
    check("pyro_ai.cryo runs cleanly", rc == 0 and len(lines) == 5, f"rc={rc} lines={lines!r} err={err!r}")
    if len(lines) == 5:
        check("pyro_inspect + pyro_audit pure -> low risk", lines[0] == "true|low|true", lines[0])
        check("pyro_audit writer -> high risk + fs.write", lines[1] == "high|fs.write", lines[1])
        man_obj = json.loads(lines[2])
        fn_names = [fn['name'] for fn in man_obj.get('exported_functions', [])]
        check("pyro_ai_manifest exports add & greet", 'add' in fn_names and 'greet' in fn_names, str(man_obj))
        tools_obj = json.loads(lines[3])
        tool_names = [t['function']['name'] for t in tools_obj]
        check("pyro_to_tools_json generates OpenAI/Anthropic schemas",
              'add' in tool_names and 'greet' in tool_names and tools_obj[0]['type'] == 'function',
              str(tools_obj))
        check("pyro_ai_safe_call returns 123 with audit_risk=low", lines[4] == "true|123|low", lines[4])

    # ── 3. cryoc_native.exe inspect, audit, call (with PATH="") ──
    print("[18.3] cryoc_native inspect / audit / call (PATH='')")
    r_ins = subprocess.run([native_exe, 'inspect', pure_pyro, '--json'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=no_toolchain_env(), timeout=30)
    ins_ok = r_ins.returncode == 0
    ins_obj = json.loads(r_ins.stdout) if ins_ok and r_ins.stdout.strip().startswith('{') else {}
    check("cryoc_native inspect --json (PATH='')",
          ins_ok and ins_obj.get('risk_level') == 'low' and 'add' in ins_obj.get('functions', []),
          f"rc={r_ins.returncode} out={r_ins.stdout!r} err={r_ins.stderr!r}")

    r_aud = subprocess.run([native_exe, 'audit', priv_pyro],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=no_toolchain_env(), timeout=30)
    check("cryoc_native audit flags high risk & fs.write (PATH='')",
          r_aud.returncode == 0 and 'high' in r_aud.stdout and 'fs.write' in r_aud.stdout,
          f"rc={r_aud.returncode} out={r_aud.stdout!r} err={r_aud.stderr!r}")

    r_cal = subprocess.run([native_exe, 'call', pure_pyro, 'add', '19', '23'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=no_toolchain_env(), timeout=30)
    check("cryoc_native call executes exported fn (PATH='')",
          r_cal.returncode == 0 and r_cal.stdout.strip() == '42',
          f"rc={r_cal.returncode} out={r_cal.stdout!r} err={r_cal.stderr!r}")

    # ── 4. Polyglot bridge: polyglot_exec + inline >Python/>Node on pyro ──
    print("[18.2] polyglot_exec & inline >Python/>Node blocks on pyro")
    pg_drv = os.path.join(tmp, 'pg_drv.cryo')
    with open(pg_drv, 'w', encoding='utf-8') as f:
        f.write(
            'string payload = json_encode({"x": 21});\n'
            'map<string, any> p1 = polyglot_exec("python", "import json,os; d=json.loads(os.environ[\'CRYO_INPUT\']); print(d[\'x\']*2)", payload);\n'
            'map<string, any> p2 = polyglot_exec("node", "const d=JSON.parse(process.env.CRYO_INPUT); console.log(d.x*3);", payload);\n'
            'print(to_string(p1["ok"]) + "|" + trim(to_string(p1["stdout"])) + "|" + to_string(p2["ok"]) + "|" + trim(to_string(p2["stdout"])));\n'
        )
    for be in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(pg_drv, backend=be)
        check(f"polyglot_exec python+node [{be}]",
              rc == 0 and out == "true|42|true|63\n",
              f"rc={rc} out={out!r} err={err!r}")

    inline_pg = os.path.join(tmp, 'inline_pg.cryo')
    with open(inline_pg, 'w', encoding='utf-8') as f:
        f.write(
            'import >Python<\n'
            'import >Node<\n'
            'int base = 15;\n'
            '>Python(\n'
            'import json, os\n'
            'd = json.loads(os.environ["CRYO_INPUT"])\n'
            'print("py:" + str(d["b"] + 5))\n'
            ')<b = base>\n'
            '>Node(\n'
            'const d = JSON.parse(process.env.CRYO_INPUT);\n'
            'console.log("js:" + (d.b * 2));\n'
            ')<b = base>\n'
        )
    rc, out, err = run_cryo(inline_pg, backend='pyro')
    check("inline >Python and >Node blocks run directly on --backend pyro",
          rc == 0 and out == "py:20\njs:30\n",
          f"rc={rc} out={out!r} err={err!r}")

    # ── 5. cryoc bindgen: Python, Node, Go, C host bindings ──
    print("[18.4] cryoc bindgen (python, node, go, c)")
    py_bind = os.path.join(tmp, 'pure_math_cryo.py')
    js_bind = os.path.join(tmp, 'pure_math_cryo.js')
    go_bind = os.path.join(tmp, 'pure_math_cryo.go')
    c_bind  = os.path.join(tmp, 'pure_math_cryo.h')

    for lang, outp in (('python', py_bind), ('node', js_bind), ('go', go_bind), ('c', c_bind)):
        rb = subprocess.run(
            [sys.executable, CRYOC, 'bindgen', pure_cryo, '--lang', lang,
             '--pyro', pure_pyro, '--cli', native_exe, '-o', outp],
            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30,
        )
        check(f"cryoc bindgen --lang {lang}", rb.returncode == 0 and os.path.isfile(outp), rb.stderr)

    # Live-execute Python binding!
    spec = importlib.util.spec_from_file_location('pure_math_cryo', py_bind)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    check("live Python binding calls Cryo add(10, 32) == 42", mod.add(10, 32) == 42)

    # Live-execute Node.js binding!
    r_js = subprocess.run(
        ['node', '-e', f'const m = require({js_bind!r}); console.log(m.add(14, 28));'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30,
    )
    check("live Node.js binding calls Cryo add(14, 28) == 42",
          r_js.returncode == 0 and r_js.stdout.strip() == '42',
          f"rc={r_js.returncode} out={r_js.stdout!r} err={r_js.stderr!r}")

    # Live-compile & run Go binding!
    go_dir = os.path.join(tmp, 'gobind_run')
    os.makedirs(go_dir, exist_ok=True)
    go_mod_file = os.path.join(go_dir, 'pure_math_cryo.go')
    with open(go_bind, 'r', encoding='utf-8') as f:
        go_src = f.read().replace('package pure_math', 'package main')
    with open(go_mod_file, 'w', encoding='utf-8') as f:
        f.write(go_src)
    with open(os.path.join(go_dir, 'main.go'), 'w', encoding='utf-8') as f:
        f.write(
            'package main\n'
            'import "fmt"\n'
            'func main() {\n'
            '    m := NewCryoModule()\n'
            '    v, err := m.Add(11, 31)\n'
            '    if err != nil { panic(err) }\n'
            '    fmt.Println(v)\n'
            '}\n'
        )
    env_go = dict(os.environ)
    env_go['GO111MODULE'] = 'off'
    r_go = subprocess.run(['go', 'run', go_mod_file, os.path.join(go_dir, 'main.go')],
                          capture_output=True, text=True, encoding='utf-8', errors='replace', env=env_go, timeout=60)
    check("live Go binding calls Cryo Add(11, 31) == 42",
          r_go.returncode == 0 and r_go.stdout.strip() == '42',
          f"rc={r_go.returncode} out={r_go.stdout!r} err={r_go.stderr!r}")

    # Check C header shape (not compiled here — no C compiler on this machine)
    with open(c_bind, 'r', encoding='utf-8') as f:
        c_txt = f.read()
    check("C header declares cryo_add & cryo_call_raw",
          'int64_t cryo_add(int64_t a, int64_t b);' in c_txt and 'cryo_call_raw' in c_txt)

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(0 if _failed == 0 else 1)
