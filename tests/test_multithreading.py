#!/usr/bin/env python3
# ============================================================
#  Phase 19 — Real OS Multi-Threading, Channels, Mutexes,
#             Lock-Free Atomics & Cryo/lib/threads.cryo Tests
# ============================================================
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


def run_cryo(src: str, backend: str = 'pyro'):
    with tempfile.NamedTemporaryFile('w', suffix='.cryo', delete=False, encoding='utf-8') as f:
        f.write(src)
        path = f.name
    try:
        r = subprocess.run(
            [sys.executable, CRYOC, path, '--backend', backend, '--run'],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=90, cwd=ROOT,
        )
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
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# ── 1. cpu_count() across all 4 backends ─────────────────────
print("[19] cpu_count() across pyro, go, node, python")
for be in ('pyro', 'go', 'node', 'python'):
    rc, out, err = run_cryo('print(cpu_count() >= 1);\n', backend=be)
    check(f"cpu_count() >= 1 [{be}]", rc == 0 and out == "true\n", f"rc={rc} out={out!r} err={err!r}")


# ── 2. Real parallel overlap & CPU work (pyro + go) ──────────
print("[19] thread_spawn, thread_join, wall-clock overlap & CPU work")
SRC_OVERLAP = """
fn fib(int n) -> int ={
    if (n < 2) { return n; }
    return fib(n - 1) + fib(n - 2);
}

int t0 = monotonic_ms();
int h1 = thread_spawn(() => { sleep(120); return fib(22); });
int h2 = thread_spawn(() => { sleep(120); return fib(22); });
int h3 = thread_spawn(() => { sleep(120); return fib(22); });
int h4 = thread_spawn(() => { sleep(120); return fib(22); });
any[] vals = thread_join_all([h1, h2, h3, h4]);
int dt = monotonic_ms() - t0;

// Idempotent second join returns cached value
any again = thread_join(h1);
print(to_string(vals[0]) + "," + to_string(vals[3]) + "," + to_string(again));
print(dt < 380);
"""
for be in ('pyro', 'go'):
    rc, out, err = run_cryo(SRC_OVERLAP, backend=be)
    check(
        f"4 OS threads overlap (<380ms vs 480ms seq) + idempotent join [{be}]",
        rc == 0 and out == "17711,17711,17711\ntrue\n",
        f"rc={rc} out={out!r} err={err!r}",
    )


# ── 3. High-contention lock-free atomics (add & CAS) ─────────
print("[19] lock-free atomics under 8-thread contention")
SRC_ATOMICS = """
int counter = atomic_new(0);
int[] tids = [];
int t = 0;
while (t < 8) {
    int tid = thread_spawn(() => {
        int i = 0;
        while (i < 500) {
            atomic_add(counter, 1);
            i = i + 1;
        }
        return 0;
    });
    tids.push(tid);
    t = t + 1;
}
thread_join_all(tids);
print(atomic_load(counter));

// Lock-free CAS spin increment across 4 threads x 200
int cas_c = atomic_new(0);
int[] ctids = [];
int k = 0;
while (k < 4) {
    int tid = thread_spawn(() => {
        int i = 0;
        while (i < 200) {
            while (true) {
                int cur = atomic_load(cas_c);
                if (atomic_cas(cas_c, cur, cur + 1)) { break; }
            }
            i = i + 1;
        }
        return 0;
    });
    ctids.push(tid);
    k = k + 1;
}
thread_join_all(ctids);
print(atomic_load(cas_c));

atomic_store(cas_c, 77);
print(atomic_load(cas_c));
"""
for be in ('pyro', 'go'):
    rc, out, err = run_cryo(SRC_ATOMICS, backend=be)
    check(
        f"8-thread atomic_add (4000) + 4-thread atomic_cas (800) [{be}]",
        rc == 0 and out == "4000\n800\n77\n",
        f"rc={rc} out={out!r} err={err!r}",
    )


# ── 4. Mutex + defer mutex_unlock + with_lock ────────────────
print("[19] mutex_lock / defer mutex_unlock / with_lock")
SRC_MUTEX = """
int lk = mutex_new();
int acc = atomic_new(0);
int[] tids = [];
int t = 0;
while (t < 6) {
    int tid = thread_spawn(() => {
        int i = 0;
        while (i < 100) {
            mutex_lock(lk);
            defer mutex_unlock(lk);
            int v = atomic_load(acc);
            atomic_store(acc, v + 1);
            i = i + 1;
        }
        return 0;
    });
    tids.push(tid);
    t = t + 1;
}
thread_join_all(tids);
any wres = with_lock(lk, () => { return atomic_load(acc) + 42; });
print(atomic_load(acc));
print(wres);
"""
for be in ('pyro', 'go'):
    rc, out, err = run_cryo(SRC_MUTEX, backend=be)
    check(
        f"6-thread mutex critical section (600) + with_lock [{be}]",
        rc == 0 and out == "600\n642\n",
        f"rc={rc} out={out!r} err={err!r}",
    )


# ── 5. Thread-safe CSP Channels (multi-producer / multi-consumer) ──
print("[19] channels: multi-producer, multi-consumer, try_recv, close")
SRC_CHANS = """
// Non-blocking try_recv lifecycle
int c0 = chan_new(2);
map<string, any> e0 = chan_try_recv(c0);
print(to_string(e0["ok"]) + "|" + to_string(e0["closed"]));
chan_send(c0, 99);
map<string, any> e1 = chan_try_recv(c0);
print(to_string(e1["ok"]) + "|" + to_string(e1["value"]) + "|" + to_string(e1["closed"]));
chan_close(c0);
map<string, any> e2 = chan_try_recv(c0);
print(to_string(e2["ok"]) + "|" + to_string(e2["closed"]));
print(chan_send(c0, 123));

// 4 producers -> buffered channel -> 2 consumers -> exact sum(1..80) = 3240
int work_ch = chan_new(16);
int total = atomic_new(0);

int[] prods = [];
int p = 0;
while (p < 4) {
    int base = p * 20;
    int ptid = thread_spawn(() => {
        int i = 1;
        while (i <= 20) {
            chan_send(work_ch, base + i);
            i = i + 1;
        }
        return 0;
    });
    prods.push(ptid);
    p = p + 1;
}

int[] cons = [];
int c = 0;
while (c < 2) {
    int ctid = thread_spawn(() => {
        while (true) {
            any v = chan_recv(work_ch);
            if (v == null) { break; }
            atomic_add(total, to_int(v));
        }
        return 0;
    });
    cons.push(ctid);
    c = c + 1;
}

thread_join_all(prods);
chan_close(work_ch);
thread_join_all(cons);
print(atomic_load(total));
"""
for be in ('pyro', 'go'):
    rc, out, err = run_cryo(SRC_CHANS, backend=be)
    check(
        f"channels lifecycle + 4P/2C pipeline sum=3240 [{be}]",
        rc == 0 and out == "false|false\ntrue|99|false\nfalse|true\nfalse\n3240\n",
        f"rc={rc} out={out!r} err={err!r}",
    )


# ── 6. Cryo/lib/threads.cryo (parallel_map, parallel_for, atomic_max/min) ──
print("[19] Cryo/lib/threads.cryo structured patterns")
threads_lib = os.path.join(ROOT, 'Cryo', 'lib', 'threads.cryo').replace('\\', '/')
SRC_LIB = f"""
import "{threads_lib}"

any[] nums = [1, 2, 3, 4, 5, 6, 7, 8];
any[] sq = parallel_map(nums, 4, (any x) => {{
    int n = to_int(x);
    return n * n;
}});
print(to_string(sq[0]) + "," + to_string(sq[3]) + "," + to_string(sq[7]));

int pf_sum = atomic_new(0);
int ran = parallel_for(100, 4, (int i) => {{
    atomic_add(pf_sum, i + 1);
    return 0;
}});
print(to_string(ran) + "|" + to_string(atomic_load(pf_sum)));

int hi = atomic_new(0);
int lo = atomic_new(1000);
atomic_max(hi, 42);
atomic_max(hi, 17);
atomic_min(lo, 12);
atomic_min(lo, 99);
print(to_string(atomic_load(hi)) + "|" + to_string(atomic_load(lo)));
"""
rc, out, err = run_cryo(SRC_LIB, backend='pyro')
check(
    "Cryo/lib/threads.cryo parallel_map + parallel_for + atomic_max/min [pyro]",
    rc == 0 and out == "1,16,64\n100|5050\n42|12\n",
    f"rc={rc} out={out!r} err={err!r}",
)


# ── 7. Worker exception propagation to thread_join (catchable) ──
print("[19] worker error propagation to thread_join")
SRC_ERR = """
int h = thread_spawn(() => {
    throw("worker-kaboom");
    return 0;
});
string caught = "none";
try {
    thread_join(h);
} catch (string e) {
    caught = e;
}
print(contains(caught, "worker-kaboom"));
"""
for be in ('pyro', 'go'):
    rc, out, err = run_cryo(SRC_ERR, backend=be)
    check(
        f"worker throw caught on thread_join [{be}]",
        rc == 0 and out == "true\n",
        f"rc={rc} out={out!r} err={err!r}",
    )


# ── 8. Explicit refusals on node & python ────────────────────
print("[19] explicit refusals on single-threaded backends")
with tempfile.NamedTemporaryFile('w', suffix='.cryo', delete=False, encoding='utf-8') as f:
    f.write('int a = atomic_new(1); print(atomic_load(a));\n')
    ref_path = f.name
try:
    for be in ('node', 'python'):
        r = subprocess.run([sys.executable, CRYOC, ref_path, '--backend', be],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        comb = (r.stdout or '') + (r.stderr or '')
        check(f"atomic_new explicitly refused on [{be}]",
              r.returncode != 0 and 'use --backend pyro or go' in comb,
              comb[:200])
finally:
    os.unlink(ref_path)


# ── 9. C# VM parity check ────────────────────────────────────
cs_dll = os.path.join(ROOT, 'build', 'pyrovm_cs.dll')
if os.path.isfile(cs_dll) and shutil.which('dotnet'):
    print("[19] C# VM multi-threading parity")
    with tempfile.NamedTemporaryFile('w', suffix='.cryo', delete=False, encoding='utf-8') as f:
        f.write(
            'int c = atomic_new(0);\n'
            'int ch = chan_new(4);\n'
            'int h1 = thread_spawn(() => { atomic_add(c, 10); chan_send(ch, 21); return 1; });\n'
            'int h2 = thread_spawn(() => { atomic_add(c, 32); chan_send(ch, 21); return 2; });\n'
            'thread_join(h1); thread_join(h2);\n'
            'int s = to_int(chan_recv(ch)) + to_int(chan_recv(ch));\n'
            'print(to_string(atomic_load(c)) + "|" + to_string(s) + "|" + to_string(cpu_count() >= 1));\n'
        )
        cs_src = f.name
    cs_pyro = cs_src + '.pyro'
    try:
        rc_c = subprocess.run([sys.executable, CRYOC, cs_src, '--backend', 'pyro', '-o', cs_pyro],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30).returncode
        r_cs = subprocess.run(['dotnet', cs_dll, cs_pyro], capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        cs_out = (r_cs.stdout or '').replace('\r\n', '\n')
        check("C# VM executes thread_spawn + atomics + channels + cpu_count",
              rc_c == 0 and r_cs.returncode == 0 and cs_out == "42|42|true\n",
              f"rc={r_cs.returncode} out={cs_out!r} err={r_cs.stderr!r}")
    finally:
        for p in (cs_src, cs_pyro):
            if os.path.exists(p):
                os.unlink(p)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(0 if _failed == 0 else 1)
