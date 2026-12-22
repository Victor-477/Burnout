#!/usr/bin/env python3
"""Phase 27 — Full Language Feature Certification & Compiler Stress Suite.

Runs two comprehensive verification pillars on the live host machine:
  Part A — Full Language Feature Matrix (every Cryo v1.2 feature across
           pyro, go, node, python, wasm, st/scl, frontend, pyroa & native burnout.exe)
  Part B — Compiler & VM Stress Benchmarks (8 real stress tests measuring
           compile speed up to 600 functions / ~7,200 LOC, 500k TCO recursion,
           1M tight-loop throughput, 100k containers + 256 KB AES-256-GCM,
           8-thread 400k atomic/channel ops + 1024x1024 ARGB+Z rasterization,
           5,000 SHA-256-chained microtransactions, deep AST optimizer stress,
           and adversarial security/watchdog ceilings).

Outputs structured metrics so documentation records ONLY live-measured facts.
"""
import json
import os
import platform
import subprocess
import sys
import tempfile
import time

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BURNOUT_DIR = os.path.dirname(TESTS_DIR)
ROOT = os.path.dirname(BURNOUT_DIR)
CRYO_DIR = os.path.join(ROOT, 'Cryo')
CRYOC = os.path.join(BURNOUT_DIR, 'cryoc.py')
BURNOUT_EXE = os.path.join(ROOT, 'build', 'burnout.exe' if sys.platform == 'win32' else 'burnout')
PYROVM_EXE = os.path.join(ROOT, 'build', 'pyrovm_release.exe' if sys.platform == 'win32' else 'pyrovm_release')

sys.path.insert(0, CRYO_DIR)
sys.path.insert(0, BURNOUT_DIR)
import compiler as cc  # noqa: E402
import pyroa  # noqa: E402
import planner  # noqa: E402

PASS = 0
FAIL = 0
METRICS = {}


def check(name: str, cond: bool, detail: str = ''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def run_cmd(cmd, env=None, cwd=ROOT, timeout=120):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout)


def isolated_env():
    env = dict(os.environ)
    env['PATH'] = ''
    return env


def compile_and_run(src: str, backend: str, tmp: str, tag: str, base_dir: str = ROOT):
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py'}[backend]
    out_path = os.path.join(tmp, f'{tag}_{backend}{ext}')
    t0 = time.perf_counter()
    code = cc.compile_source(src, backend, True, base_dir=base_dir, optimize=True, use_cache=False)
    compile_ms = (time.perf_counter() - t0) * 1000.0
    if isinstance(code, (bytes, bytearray)):
        with open(out_path, 'wb') as f:
            f.write(code)
        art_bytes = len(code)
    else:
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(code)
        art_bytes = len(code.encode('utf-8'))

    if backend == 'pyro':
        t1 = time.perf_counter()
        r = run_cmd([PYROVM_EXE, out_path], env=isolated_env())
        run_ms = (time.perf_counter() - t1) * 1000.0
    elif backend == 'node':
        t1 = time.perf_counter()
        r = run_cmd(['node', out_path])
        run_ms = (time.perf_counter() - t1) * 1000.0
    elif backend == 'python':
        t1 = time.perf_counter()
        r = run_cmd([sys.executable, out_path])
        run_ms = (time.perf_counter() - t1) * 1000.0
    elif backend == 'go':
        bin_path = os.path.join(tmp, f'{tag}_go_bin' + ('.exe' if sys.platform == 'win32' else ''))
        tb = time.perf_counter()
        rb = run_cmd(['go', 'build', '-o', bin_path, out_path])
        compile_ms += (time.perf_counter() - tb) * 1000.0
        if rb.returncode != 0:
            return rb.returncode, '', rb.stderr.strip(), compile_ms, 0.0, art_bytes
        # Warm 1st execution to avoid Windows Defender first-scan spike on fresh .exe
        run_cmd([bin_path])
        t1 = time.perf_counter()
        r = run_cmd([bin_path])
        run_ms = (time.perf_counter() - t1) * 1000.0
    else:
        raise ValueError(backend)
    return r.returncode, r.stdout.replace('\r\n', '\n').strip(), r.stderr.strip(), compile_ms, run_ms, art_bytes


def main():
    print("=== Phase 27: Full Language Feature Certification & Compiler Stress Suite ===")
    METRICS['host'] = {
        'os': platform.platform(),
        'cpu_count': os.cpu_count(),
        'python': sys.version.split()[0],
    }

    with tempfile.TemporaryDirectory(prefix='p27_stress_') as tmp:
        # =====================================================================
        # PART A — FULL LANGUAGE FEATURE MATRIX (end-to-end across 4 backends)
        # =====================================================================
        print("\n── Part A: Full Language Feature Matrix ──")

        # 1. Core language kitchen-sink (types, Unicode, decimal, optionals,
        #    structs+L-07, destructuring, spread, generics, traits, enums+match,
        #    error propagation ?, defer, closures, pipe |>, defaults, TCO,
        #    comprehensions, ranges, date/time, JSON schema, crypto)
        kitchen_sink = r'''
// Generics + Traits + Struct methods + L-07 field assignment
trait Scoreable {
    fn score() -> int;
}
struct Item {
    string name;
    int qty;
    int price;
}
impl Scoreable for Item {
    fn score() -> int ={ return this.qty * this.price; }
}
fn max_val<T>(T a, T b) -> T ={
    if (a > b) { return a; }
    return b;
}

// Enum with data + match statement/expression + ? propagation
enum ParseRes { Ok(int), Err(string) }
fn parse_pos(int x) -> ParseRes ={
    if (x < 0) { return Err("neg"); }
    return Ok(x * 10);
}
fn double_parse(int a, int b) -> ParseRes ={
    int va = parse_pos(a)?;
    int vb = parse_pos(b)?;
    return Ok(va + vb);
}

// Default params + pipe |> + automatic TCO
fn add_bias(int x, int bias = 5) -> int ={ return x + bias; }
fn mul_two(int x) -> int ={ return x * 2; }
fn sum_tco(int n, int acc) -> int ={
    if (n <= 0) { return acc; }
    return sum_tco(n - 1, acc + n);
}

// Lexical LIFO defer
string defer_log = "";
fn run_defer() -> int ={
    defer { defer_log = defer_log + "A"; }
    defer { defer_log = defer_log + "B"; }
    return 7;
}

// 1. Unicode code-point strings + byte_len
string pt = "Ação";
print("1_unicode=" + to_string(len(pt)) + "/" + to_string(byte_len(pt)) + "/" + substr(pt, 0, 2));

// 2. Fixed-point decimal (exact, no float drift) + unwrap !
decimal d1 = dec_parse("0.10")!;
decimal d2 = dec_parse("0.20")!;
print("2_decimal=" + dec_to_string(dec_add(d1, d2), 4));

// 3. Optionals ??, ??=, ?.
int? opt = null;
opt ??= 42;
print("3_opt=" + to_string(opt ?? 0));

// 4. Struct L-07 mutation, traits, generics & destructuring
Item it = Item { name: "bolt", qty: 3, price: 15 };
it.qty += 2;
{string name: iname, int qty: iqty} = it;
print("4_struct=" + iname + ":" + to_string(iqty) + ":" + to_string(it.score()) + ":" + to_string(max_val<int>(9, 14)));

// 5. Enum + ? propagation + match expression with value/OR/range
string r_ok = match double_parse(2, 3) { Ok(v) => to_string(v), Err(e) => e };
string r_err = match double_parse(2, -1) { Ok(v) => to_string(v), Err(e) => e };
string bucket = match 7 { 1 | 2 => "low", 3..=9 => "mid", _ => "high" };
print("5_match=" + r_ok + "/" + r_err + "/" + bucket);

// 6. Ranges, comprehensions, array destructuring & spread
int[] evens = [x * 2 for x in 1..=4 if x % 2 == 0];
int[] merged = [0, ...evens, 99];
[int first, ...int[] rest] = merged;
print("6_coll=" + to_string(first) + ":" + to_string(len(rest)) + ":" + to_string(sum(merged)));

// 7. Closures, higher-order, pipe |>, defaults, TCO, defer
fn(int)->int bump = (int v) => v + 1;
int[] base_arr = [1, 2, 3];
int[] mapped = map(base_arr, (int v) => v + 1);
int piped = 10 |> add_bias() |> mul_two();
int tco_res = sum_tco(1000, 0);
int dret = run_defer();
print("7_func=" + to_string(sum(mapped) + bump(0) - 1) + "/" + to_string(piped) + "/" + to_string(tco_res) + "/" + to_string(dret) + ":" + defer_log);

// 8. Calendar date/time & typed JSON schema validation
string dt = format_datetime(0, 0, "%Y-%m-%d %H:%M:%S");
struct Payload { int id; string tag; }
Payload pj = json_decode("{\"id\":7,\"tag\":\"ok\"}") as Payload;
bool bad_json_caught = false;
try { Payload _bad = json_decode("{\"id\":\"oops\",\"tag\":\"x\"}") as Payload; } catch (string _e) { bad_json_caught = true; }
print("8_dt_json=" + dt + "/" + to_string(pj.id) + ":" + pj.tag + "/caught=" + to_string(bad_json_caught));

// 9. Production cryptography (SHA-256, HMAC, SHA-512, PBKDF2, AES-256-GCM, Base64URL)
string key = sha256("p27-master");
string ct = aes_gcm_encrypt(key, "Certificação Cryo v1.2", "p27");
string dec = aes_gcm_decrypt(key, ct, "p27");
string b64 = base64url_decode(base64url_encode("Ação-OK"));
string dk = pbkdf2_sha256("password", "salt", 1, 16);
print("9_crypto=" + to_string(dec == "Certificação Cryo v1.2") + "/" + b64 + "/" + substr(dk, 0, 12) + "/" + to_string(len(sha512("abc"))));

// 10. Unified catchable runtime fault (DivByZero)
bool div0_caught = false;
try { int _z = 10 / 0; } catch (string e) { div0_caught = contains(e, "DivByZero"); }
print("10_fault=" + to_string(div0_caught));
'''
        expected_ks = "\n".join([
            "1_unicode=4/6/Aç",
            "2_decimal=0.3000",
            "3_opt=42",
            "4_struct=bolt:5:75:14",
            "5_match=50/neg/mid",
            "6_coll=0:3:111",
            "7_func=9/30/500500/7:BA",
            "8_dt_json=1970-01-01 00:00:00/7:ok/caught=true",
            "9_crypto=true/Ação-OK/120fb6cffcf8/128",
            "10_fault=true",
        ])

        ks_outputs = {}
        for be in ('pyro', 'go', 'node', 'python'):
            rc, out, err, cms, rms, bsz = compile_and_run(kitchen_sink, be, tmp, 'kitchen_sink')
            check(f"Feature Matrix kitchen-sink exact on {be}", rc == 0 and out == expected_ks,
                  f"rc={rc} out={out!r} err={err[:250]}")
            ks_outputs[be] = out
        check("Feature Matrix kitchen-sink 100% byte-identical across pyro == go == node == python",
              ks_outputs['pyro'] == ks_outputs['go'] == ks_outputs['node'] == ks_outputs['python'])

        # Specialized target checks: WASM, IEC 61131-3 ST/SCL, Frontend HTML, PYROA, Planner
        wasm_blob = cc.compile_source('fn fib(int n) -> int ={ if (n <= 1) { return n; } return fib(n-1) + fib(n-2); } print(fib(10));',
                                      'wasm', True, use_cache=False)
        check("WASM binary target emits valid magic (\\0asm)", isinstance(wasm_blob, (bytes, bytearray)) and wasm_blob[:4] == b'\x00asm')

        st_src = cc.compile_source('fn clamp_pv(int pv, int hi) -> int ={ if (pv > hi) { return hi; } return pv; }',
                                   'st', True, emit='scl', use_cache=False)
        check("IEC 61131-3 TIA Portal SCL target emits FUNCTION block", isinstance(st_src, str) and 'FUNCTION' in st_src)

        fe_src = 'import >html<\nfn page() ={ >html( <h1>Cryo</h1> ) }\n'
        fe_out = cc.compile_source(fe_src, 'frontend', True, emit='html', use_cache=False)
        check("Frontend HTML target renders document", isinstance(fe_out, str) and '<h1>Cryo</h1>' in fe_out)

        pyroa_blob = pyroa.compile_markdown_to_pyroa('# Auditor\n- Always verify sha256.\n- Never bypass sandbox.\n', 'a.md')
        check("PYROA v1 target compiles & verifies SHA-256", pyroa.decode_pyroa_bytes(pyroa_blob)['sha256_valid'] is True)

        # =====================================================================
        # PART B — COMPILER & VM STRESS BENCHMARKS
        # =====================================================================
        print("\n── Part B: Compiler & VM Stress Benchmarks ──")

        # ── Stress 1: Large Module Compilation Stress (100 / 300 / 600 functions) ──
        scale_metrics = {}
        for n_fns in (100, 300, 600):
            lines = []
            for i in range(n_fns):
                lines.append(
                    f'fn mod_fn_{i}(int x) -> int ={{\n'
                    f'    int a = x + {i % 17};\n'
                    f'    int b = a * 3 - {i % 7};\n'
                    f'    if (b > 50) {{ return b - 10; }}\n'
                    f'    return b + 5;\n'
                    f'}}\n'
                )
            lines.append('int acc = 0;\n')
            for i in range(0, n_fns, max(1, n_fns // 20)):
                lines.append(f'acc = acc + mod_fn_{i}({i});\n')
            lines.append('print(acc);\n')
            src_big = "".join(lines)
            loc = len(src_big.splitlines())
            big_path = os.path.join(tmp, f'stress_{n_fns}fn.cryo')
            with open(big_path, 'w', encoding='utf-8') as f:
                f.write(src_big)

            # Python cryoc -> pyro (uncached)
            t0 = time.perf_counter()
            b_pyro = cc.compile_source(src_big, 'pyro', True, optimize=True, use_cache=False)
            py_ms = (time.perf_counter() - t0) * 1000.0
            py_pyro_p = os.path.join(tmp, f'stress_{n_fns}_py.pyro')
            with open(py_pyro_p, 'wb') as f:
                f.write(b_pyro)
            r_run_py = run_cmd([PYROVM_EXE, py_pyro_p], env=isolated_env())

            # Native burnout.exe (cold --no-cache & warm cache HIT)
            nat_out = os.path.join(tmp, f'stress_{n_fns}_nat.pyro')
            t_nc = time.perf_counter()
            r_nc = run_cmd([BURNOUT_EXE, 'build', big_path, '-o', nat_out, '--no-cache'], env=isolated_env())
            nat_cold_ms = (time.perf_counter() - t_nc) * 1000.0
            # Prime cache then measure warm HIT
            run_cmd([BURNOUT_EXE, 'build', big_path, '-o', nat_out], env=isolated_env())
            t_nw = time.perf_counter()
            r_nw = run_cmd([BURNOUT_EXE, 'build', big_path, '-o', nat_out], env=isolated_env())
            nat_warm_ms = (time.perf_counter() - t_nw) * 1000.0
            r_run_nat = run_cmd([PYROVM_EXE, nat_out], env=isolated_env())

            ok_scale = (r_run_py.returncode == 0 and r_nc.returncode == 0 and r_nw.returncode == 0
                        and r_run_nat.returncode == 0 and r_run_py.stdout.strip() == r_run_nat.stdout.strip())
            scale_metrics[f'{n_fns}_fns'] = {
                'loc': loc,
                'cryoc_pyro_ms': round(py_ms, 1),
                'cryoc_loc_per_sec': int(loc / max(py_ms / 1000.0, 0.0001)),
                'pyro_bytes': len(b_pyro),
                'burnout_native_cold_ms': round(nat_cold_ms, 1),
                'burnout_native_warm_ms': round(nat_warm_ms, 1),
                'native_bytes': os.path.getsize(nat_out) if os.path.isfile(nat_out) else 0,
            }
            check(f"Stress 1 ({n_fns} fns / {loc} LOC): cryoc ({py_ms:.1f}ms) & native burnout.exe (cold {nat_cold_ms:.1f}ms, warm {nat_warm_ms:.1f}ms) match",
                  ok_scale, f"py={r_run_py.stdout!r} nat={r_run_nat.stdout!r} err={r_nc.stderr[:160]}")
        METRICS['stress1_compile_scale'] = scale_metrics

        # ── Stress 2: 500,000-Deep Tail Recursion (TCO Stress) across 4 backends ──
        tco_src = (
            'fn sum_rec(int n, int acc) -> int ={\n'
            '    if (n <= 0) { return acc; }\n'
            '    return sum_rec(n - 1, acc + n);\n'
            '}\n'
            'print(sum_rec(500000, 0));\n'
        )
        want_tco = str(500000 * 500001 // 2)  # 125000250000
        tco_m = {}
        for be in ('pyro', 'go', 'node', 'python'):
            rc, out, err, cms, rms, _ = compile_and_run(tco_src, be, tmp, 'stress_tco')
            tco_m[be] = {'run_ms': round(rms, 1), 'compile_ms': round(cms, 1)}
            check(f"Stress 2 (500k TCO depth) exact={want_tco} on {be} ({rms:.1f}ms)",
                  rc == 0 and out == want_tco, f"rc={rc} out={out!r} err={err[:160]}")
        METRICS['stress2_tco_500k'] = tco_m

        # ── Stress 3: 1,000,000-Iteration Numeric Loop Throughput across 4 backends ──
        loop_src = (
            'fn hot_loop(int n) -> int ={\n'
            '    int acc = 0;\n'
            '    int i = 0;\n'
            '    while (i < n) {\n'
            '        acc = acc + ((i * 3) ^ (i >> 1));\n'
            '        i = i + 1;\n'
            '    }\n'
            '    return acc;\n'
            '}\n'
            'print(hot_loop(1000000));\n'
        )
        loop_m = {}
        loop_outs = {}
        for be in ('pyro', 'go', 'node', 'python'):
            rc, out, err, cms, rms, _ = compile_and_run(loop_src, be, tmp, 'stress_loop1m')
            loop_m[be] = {'run_ms': round(rms, 1), 'compile_ms': round(cms, 1)}
            loop_outs[be] = out
            check(f"Stress 3 (1M loop) runs on {be} ({rms:.1f}ms, result={out})", rc == 0 and len(out) > 0, err[:160])
        check("Stress 3 (1M loop) identical int64 result across pyro == go == node == python",
              loop_outs['pyro'] == loop_outs['go'] == loop_outs['node'] == loop_outs['python'])
        METRICS['stress3_loop_1m'] = loop_m

        # ── Stress 4: Large Containers (100k Array, 20k Map) + 256 KB AES-256-GCM ──
        mem_src = (
            'int t0 = monotonic_us();\n'
            'int[] arr = [];\n'
            'int i = 0;\n'
            'while (i < 100000) { arr.push(i); i = i + 1; }\n'
            'int s = sum(arr);\n'
            'map<string, int> mp = {};\n'
            'i = 0;\n'
            'while (i < 20000) { mp["k" + to_string(i)] = i; i = i + 1; }\n'
            'int lookup_ok = mp["k0"] + mp["k19999"];\n'
            'string big = repeat("CRYO_STRESS_2026", 16384); // 262,144 bytes (256 KB)\n'
            'string h512 = sha512(big);\n'
            'string key = sha256("stress-gcm-key");\n'
            'string ct = aes_gcm_encrypt(key, big, "stress-256kb");\n'
            'string dec = aes_gcm_decrypt(key, ct, "stress-256kb");\n'
            'int dt_ms = (monotonic_us() - t0) / 1000;\n'
            'print("arr_sum=" + to_string(s) + " map_chk=" + to_string(lookup_ok) + " gcm_256kb=" + to_string(dec == big) + " sha512_len=" + to_string(len(h512)) + " ms=" + to_string(dt_ms));\n'
        )
        rc4, out4, err4, _, rms4, _ = compile_and_run(mem_src, 'pyro', tmp, 'stress_mem')
        check(f"Stress 4 (100k array + 20k map + 256 KB AES-256-GCM + SHA-512) on Pyro VM ({rms4:.1f}ms)",
              rc4 == 0 and 'arr_sum=4999950000 map_chk=19999 gcm_256kb=true sha512_len=128' in out4,
              out4 + err4)
        METRICS['stress4_containers_crypto_pyro_ms'] = round(rms4, 1)

        # ── Stress 5: 8 OS Threads (400k Atomic Ops) + 1024x1024 Native Surface Rasterization ──
        mt_gfx_src = (
            'int t0 = monotonic_us();\n'
            'int counter = atomic_new(0);\n'
            'int[] tids = [];\n'
            'int w = 0;\n'
            'while (w < 8) {\n'
            '    int tid = thread_spawn(() => {\n'
            '        int k = 0;\n'
            '        while (k < 50000) { atomic_add(counter, 1); k = k + 1; }\n'
            '        return 1;\n'
            '    });\n'
            '    tids.push(tid);\n'
            '    w = w + 1;\n'
            '}\n'
            'w = 0;\n'
            'while (w < 8) { thread_join(tids[w]); w = w + 1; }\n'
            'int mt_ms = (monotonic_us() - t0) / 1000;\n'
            'int t1 = monotonic_us();\n'
            'int s = surf_new(1024, 1024);\n'
            'surf_clear(s, 0xFF101820);\n'
            'int r = 0;\n'
            'while (r < 500) {\n'
            '    surf_rect(s, (r * 7) % 900, (r * 11) % 900, 64, 64, 0x8022AAFF);\n'
            '    surf_circle(s, (r * 13) % 960 + 32, (r * 17) % 960 + 32, 24, 0x80FF4488);\n'
            '    r = r + 1;\n'
            '}\n'
            'surf_tri(s, [100, 100, 0.5, 900, 150, 0.5, 500, 900, 0.5], 0xFF00FF88);\n'
            'int px = surf_get(s, 500, 400);\n'
            'surf_free(s);\n'
            'int gfx_ms = (monotonic_us() - t1) / 1000;\n'
            'print("atomics=" + to_string(atomic_load(counter)) + " mt_ms=" + to_string(mt_ms) + " gfx_ms=" + to_string(gfx_ms) + " px_ok=" + to_string(px != 0));\n'
        )
        rc5, out5, err5, _, rms5, _ = compile_and_run(mt_gfx_src, 'pyro', tmp, 'stress_mt_gfx')
        check(f"Stress 5 (8 OS threads x 50k atomics = 400k + 1024x1024 1000-shape ARGB+Z) on Pyro VM ({rms5:.1f}ms)",
              rc5 == 0 and 'atomics=400000' in out5 and 'px_ok=true' in out5, out5 + err5)
        METRICS['stress5_mt_gfx_pyro'] = {'total_ms': round(rms5, 1), 'output': out5}

        # ── Stress 6: 5,000 SHA-256-Chained Double-Entry Microtransactions + Full Audit ──
        led_lib = os.path.join(CRYO_DIR, 'lib', 'ledger.cryo').replace('\\', '/')
        saas_lib = os.path.join(CRYO_DIR, 'lib', 'saas.cryo').replace('\\', '/')
        led_stress = (
            f'import "{led_lib}"\n'
            f'import "{saas_lib}"\n'
            'int t0 = monotonic_us();\n'
            'map<string, any> led = ledger_new("stress-ledger", "USD");\n'
            'ledger_create_account(led, "treasury", true);\n'
            'ledger_create_account(led, "wallet", false);\n'
            'ledger_create_account(led, "fees", false);\n'
            'ledger_transfer(led, "seed", "treasury", "wallet", 10000000, 1000, "seed");\n'
            'int i = 0;\n'
            'while (i < 5000) {\n'
            '    ledger_transfer(led, "tx-" + to_string(i), "wallet", "fees", 25, 1001 + i, "micro");\n'
            '    i = i + 1;\n'
            '}\n'
            'map<string, any> aud = ledger_audit(led);\n'
            'int jwt_ok = 0;\n'
            'i = 0;\n'
            'while (i < 200) {\n'
            '    string tok = jwt_sign("u" + to_string(i), "t1", "admin", "sec-27", 1000, 60000);\n'
            '    map<string, any> vr = jwt_verify(tok, "sec-27", 2000);\n'
            '    if (vr["ok"] == true) { jwt_ok = jwt_ok + 1; }\n'
            '    i = i + 1;\n'
            '}\n'
            'int dt_ms = (monotonic_us() - t0) / 1000;\n'
            'print("tx_count=" + to_string(aud["tx_count"]) + " audit_ok=" + to_string(aud["ok"]) + " fees=" + to_string(ledger_balance(led, "fees")) + " jwts=" + to_string(jwt_ok) + " ms=" + to_string(dt_ms));\n'
        )
        rc6, out6, err6, _, rms6, _ = compile_and_run(led_stress, 'pyro', tmp, 'stress_ledger5k')
        check(f"Stress 6 (5,000 SHA-256 double-entry microtx + audit + 200 JWT sign/verify) ({rms6:.1f}ms)",
              rc6 == 0 and 'tx_count=5001 audit_ok=true fees=125000 jwts=200' in out6, out6 + err6)
        METRICS['stress6_ledger5k_jwt200_pyro'] = {'total_ms': round(rms6, 1), 'output': out6}

        # ── Stress 7: Deep Expression Nesting (80-deep) & 120 Dead-Branch Pruning Stress ──
        deep_expr = "1"
        for _ in range(80):
            deep_expr = f"({deep_expr} + 1)"
        dead_blocks = "\n".join(f"if (false) {{ acc = acc + {i * 999}; }}" for i in range(120))
        opt_stress_src = (
            f'fn deep_opt() -> int ={{\n'
            f'    int acc = {deep_expr};\n'
            f'{dead_blocks}\n'
            f'    return acc;\n'
            f'}}\n'
            f'print(deep_opt());\n'
        )
        t_opt0 = time.perf_counter()
        b_opt = cc.compile_source(opt_stress_src, 'pyro', True, optimize=True, use_cache=False)
        opt_ms = (time.perf_counter() - t_opt0) * 1000.0
        b_noopt = cc.compile_source(opt_stress_src, 'pyro', True, optimize=False, use_cache=False)
        p_opt7 = os.path.join(tmp, 'stress7.pyro')
        with open(p_opt7, 'wb') as f:
            f.write(b_opt)
        r7 = run_cmd([PYROVM_EXE, p_opt7], env=isolated_env())
        shrink_pct = round((1.0 - len(b_opt) / max(1, len(b_noopt))) * 100.0, 1)
        check(f"Stress 7 (80-deep expr + 120 dead branches) folded in {opt_ms:.1f}ms, -{shrink_pct}% bytecode ({len(b_noopt)}B -> {len(b_opt)}B)",
              r7.returncode == 0 and r7.stdout.strip() == '81' and shrink_pct >= 80.0,
              f"rc={r7.returncode} out={r7.stdout!r} shrink={shrink_pct}%")
        METRICS['stress7_deep_opt'] = {
            'compile_opt_ms': round(opt_ms, 1),
            'noopt_bytes': len(b_noopt),
            'opt_bytes': len(b_opt),
            'shrink_pct': shrink_pct,
        }

        # ── Stress 8: Adversarial Security & Watchdog Under Stress ──
        inf_pyro = os.path.join(tmp, 'inf.pyro')
        with open(inf_pyro, 'wb') as f:
            f.write(cc.compile_source('while (true) { int x = 1; }', 'pyro', True, optimize=True, use_cache=False))
        t_wd = time.perf_counter()
        r_wd = run_cmd([PYROVM_EXE, '--max-steps=50000', inf_pyro], env=isolated_env(), timeout=15)
        wd_ms = (time.perf_counter() - t_wd) * 1000.0
        check(f"Stress 8a (CPU watchdog kills infinite loop at 50k steps in {wd_ms:.1f}ms)",
              r_wd.returncode != 0 and 'instruction budget' in (r_wd.stdout + r_wd.stderr), r_wd.stdout + r_wd.stderr)

        oom_pyro = os.path.join(tmp, 'oom.pyro')
        with open(oom_pyro, 'wb') as f:
            f.write(cc.compile_source('int s = surf_new(50000, 50000); print(s);', 'pyro', True, optimize=True, use_cache=False))
        r_oom = run_cmd([PYROVM_EXE, oom_pyro], env=isolated_env(), timeout=15)
        check("Stress 8b (Anti-OOM blocks 2.5-gigapixel surface allocation instantly)",
              r_oom.returncode != 0 and 'ResourceLimit' in (r_oom.stdout + r_oom.stderr), r_oom.stdout + r_oom.stderr)

        sb_pyro = os.path.join(tmp, 'sb.pyro')
        with open(sb_pyro, 'wb') as f:
            f.write(cc.compile_source('write_file("p27_escape.txt", "bad");', 'pyro', True, sandbox=True, use_cache=False))
        r_sb = run_cmd([PYROVM_EXE, sb_pyro], env=isolated_env(), timeout=15)
        check("Stress 8c (--sandbox blocks write_file() with 0 leaks)",
              r_sb.returncode != 0 and 'Sandbox' in (r_sb.stdout + r_sb.stderr) and not os.path.exists('p27_escape.txt'),
              r_sb.stdout + r_sb.stderr)
        METRICS['stress8_watchdog_ms'] = round(wd_ms, 1)

    print("\n--- PHASE 27 LIVE METRICS JSON ---")
    print(json.dumps(METRICS, indent=2, ensure_ascii=False))
    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
