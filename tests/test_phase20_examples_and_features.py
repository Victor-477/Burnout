#!/usr/bin/env python3
# ============================================================
#  Phase 20 — Advanced Language Features, 4 Advanced Examples
#             & 3 AI / .pyro Agent Examples (incl. Live Mock LLM)
# ============================================================
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading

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


def run_cryo(src_path: str, backend: str = 'pyro', env_overrides=None):
    cmd = [sys.executable, CRYOC, src_path, '--backend', backend, '--run']
    env = os.environ.copy()
    if env_overrides:
        for k, v in env_overrides.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                       cwd=ROOT, env=env, timeout=90)
    raw = (r.stdout or '').replace('\r\n', '\n')
    err = (r.stderr or '').replace('\r\n', '\n')
    marker = '── Running'
    if marker in raw:
        idx = raw.find(marker)
        nl = raw.find('\n', idx)
        out = raw[nl + 1:] if nl >= 0 else ''
    else:
        out = raw
    return r.returncode, out.strip(), err.strip()


def write_src(tmp_dir: str, name: str, code: str) -> str:
    p = os.path.join(tmp_dir, name)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(code)
    return p


class _MockLLMServer:
    """Minimal local OpenAI-compatible HTTP endpoint for live LLM testing."""
    def __init__(self):
        self.requests = []
        self._lock = threading.Lock()
        server_ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                raw = self.rfile.read(length).decode('utf-8', errors='replace')
                try:
                    body = json.loads(raw)
                except Exception:
                    body = {}
                with server_ref._lock:
                    server_ref.requests.append(body)
                user_msg = str(body.get('prompt', ''))
                if '[Architect]' in user_msg:
                    reply = 'vm_boundaries_clean'
                elif '[Auditor]' in user_msg:
                    reply = 'sandbox_invariants_ok'
                else:
                    reply = 'ok'
                payload = reply.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, fmt, *args):
                return

        class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self._httpd = _ThreadedHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self._httpd.server_address[1]
        self.url = f'http://127.0.0.1:{self.port}/v1/chat/completions'
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._httpd.shutdown()
        self._httpd.server_close()


tmp = tempfile.mkdtemp(prefix='cryo_p20_')
try:
    # ── 1. Struct destructuring across pyro / go / node / python ──
    print("[20.1] Struct destructuring")
    p_struct = write_src(tmp, 'struct_destr.cryo', '''
struct User {
    string name;
    int age;
    string role;
}
fn make_user() -> User ={
    return User { name: "Ada", age: 36, role: "admin" };
}
User u = User { name: "Linus", age: 54, role: "kernel" };
{string name, int age: years} = u;
{string name: n2, string role: r2} = make_user();
print(name + ":" + to_string(years) + "|" + n2 + ":" + r2);
''')
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_struct, bk)
        check(f"struct destructuring ({bk})", rc == 0 and out == "Linus:54|Ada:admin",
              f"rc={rc} out={out!r} err={err!r}")

    # ── 2. Null-coalescing assignment `??=` + lazy RHS evaluation ──
    print("[20.2] Null-coalescing assignment ??=")
    p_nc = write_src(tmp, 'null_coal_assign.cryo', '''
struct Cfg {
    string? host;
}
int[] evals = [0];
fn compute(string v) -> string ={
    evals[0] = evals[0] + 1;
    return v;
}
string? a = null;
string? b = "preset";
a ??= compute("fallback_a");
b ??= compute("should_not_run");

Cfg cfg = Cfg { host: null };
cfg.host ??= compute("127.0.0.1");
cfg.host ??= compute("ignored");

map<string, any> m = {"k1": null, "k2": "kept"};
m["k1"] ??= compute("filled");
m["k2"] ??= compute("ignored2");

print(to_string(a) + "|" + to_string(b) + "|" + to_string(cfg.host) + "|" + to_string(m["k1"]) + "|" + to_string(m["k2"]) + "|evals=" + to_string(evals[0]));
''')
    exp_nc = "fallback_a|preset|127.0.0.1|filled|kept|evals=3"
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_nc, bk)
        check(f"null-coalescing ??= ({bk})", rc == 0 and out == exp_nc,
              f"rc={rc} out={out!r} err={err!r}")

    # ── 3. Array spread & Map spread across pyro / go / node / python ──
    print("[20.3] Array & map spread")
    p_spread = write_src(tmp, 'spread.cryo', '''
int[] a = [2, 3];
int[] b = [5, 6];
int[] c = [1, ...a, 4, ...b, 7];

map<string, int> base = {"x": 1, "y": 2};
map<string, int> over = {"y": 20, "z": 30};
map<string, int> merged = {...base, ...over, "w": 40};

print(to_string(len(c)) + ":" + to_string(c[0]) + ":" + to_string(c[3]) + ":" + to_string(c[6]));
print("base_y=" + to_string(base["y"]) + "|m=" + to_string(merged["x"]) + "," + to_string(merged["y"]) + "," + to_string(merged["z"]) + "," + to_string(merged["w"]));
''')
    exp_spread = "7:1:4:7\nbase_y=2|m=1,20,30,40"
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_spread, bk)
        check(f"array+map spread ({bk})", rc == 0 and out == exp_spread,
              f"rc={rc} out={out!r} err={err!r}")

    # ── 4. Functional & reliability helpers: take, drop, chunk, unique, flatten, zip_arr, retry ──
    print("[20.4] Functional & reliability helpers")
    p_helpers = write_src(tmp, 'helpers.cryo', '''
int[] xs = [1, 2, 2, 3, 4, 4, 5];
any[] tk = take(xs, 3);
any[] dr = drop(xs, 5);
any[] uq = unique(xs);
any[] ch = chunk(uq, 2);
any[] fl = flatten([[10, 20], [30], [40, 50]]);
any[] zp = zip_arr(["a", "b", "c"], [100, 200]);

int[] tries = [0];
string ok_val = to_string(retry(3, () => {
    tries[0] = tries[0] + 1;
    if (tries[0] < 2) { throw("flaky"); }
    return "recovered_at_" + to_string(tries[0]);
}));

string caught = "";
try {
    retry(2, () => {
        throw("always_fails");
    });
} catch (string e) {
    caught = e;
}

print("tk=" + to_string(len(tk)) + "|dr=" + to_string(len(dr)) + "|uq=" + to_string(len(uq)) + "|ch=" + to_string(len(ch)));
print("fl=" + to_string(len(fl)) + ":" + to_string(fl[4]) + "|zp=" + to_string(len(zp)) + ":" + to_string(zp[1][0]) + "=" + to_string(zp[1][1]));
print("retry=" + ok_val + "|caught=" + caught);
''')
    exp_helpers = "tk=3|dr=2|uq=5|ch=3\nfl=5:50|zp=2:b=200\nretry=recovered_at_2|caught=always_fails"
    for bk in ('pyro', 'node', 'python'):
        rc, out, err = run_cryo(p_helpers, bk)
        check(f"functional+retry helpers ({bk})", rc == 0 and out == exp_helpers,
              f"rc={rc} out={out!r} err={err!r}")

    # Test retry specifically on Go backend (generic cryoRetry[T any])
    p_retry_go = write_src(tmp, 'retry_go.cryo', '''
int[] tries = [0];
string ok_val = retry(3, () => {
    tries[0] = tries[0] + 1;
    if (tries[0] < 3) { throw("net_err"); }
    return "ok_" + to_string(tries[0]);
});
string err_msg = "";
try {
    retry(2, () => {
        throw("boom");
    });
} catch (string e) {
    err_msg = e;
}
print(ok_val + "|" + err_msg);
''')
    rc, out, err = run_cryo(p_retry_go, 'go')
    check("retry helper (go)", rc == 0 and out == "ok_3|boom",
          f"rc={rc} out={out!r} err={err!r}")

    # ── 5. Module deduplication for synthetic __cryo_* helpers ──
    print("[20.5] Cross-module synthetic helper deduplication")
    write_src(tmp, 'helper_mod.cryo', '''
pub fn dedup_len(int[] arr) -> int ={
    any[] u = unique(arr);
    return len(u);
}
''')
    p_mod_user = write_src(tmp, 'mod_user.cryo', '''
import "helper_mod.cryo" as hm
any[] local_u = unique([1, 1, 2, 3]);
print(to_string(hm::dedup_len([5, 5, 6])) + "|" + to_string(len(local_u)));
''')
    rc, out, err = run_cryo(p_mod_user, 'pyro')
    check("aliased module + main sharing unique() helper", rc == 0 and out == "2|3",
          f"rc={rc} out={out!r} err={err!r}")

    # ── 6. Advanced Examples (4/4) ───────────────────────────
    print("[20.6] Advanced examples")
    ex_interp = os.path.join(ROOT, 'Cryo', 'examples', 'advanced', 'expr_interpreter.cryo')
    exp_interp = "[interpreter] session closed cleanly\nast_result=49\nast_nodes=11\npiped=152\ntco_50k=1250025000"
    for bk in ('pyro', 'node', 'python'):
        rc, out, err = run_cryo(ex_interp, bk)
        check(f"expr_interpreter.cryo ({bk})", rc == 0 and out == exp_interp,
              f"rc={rc} out={out!r} err={err!r}")

    ex_par = os.path.join(ROOT, 'Cryo', 'examples', 'advanced', 'parallel_mapreduce.cryo')
    exp_par = "cores_ok=true\nprimes_1_to_2000=303\nparallel_for=50|sum_sq=42925|max_sq=2500\ncsp_sum_1_to_40=820"
    rc, out, err = run_cryo(ex_par, 'pyro')
    check("parallel_mapreduce.cryo (pyro)", rc == 0 and out == exp_par,
          f"rc={rc} out={out!r} err={err!r}")

    ex_poly = os.path.join(ROOT, 'Cryo', 'examples', 'advanced', 'polyglot_analytics.cryo')
    exp_poly = "python_stats:LATAM:mean=283.33:median=275.0\nnode_summary:LATAM:total=1700:peak=480\ncryo_received_net=1530|count=6"
    rc, out, err = run_cryo(ex_poly, 'pyro')
    check("polyglot_analytics.cryo (pyro)", rc == 0 and out == exp_poly,
          f"rc={rc} out={out!r} err={err!r}")

    ex_res = os.path.join(ROOT, 'Cryo', 'examples', 'advanced', 'resilient_workflow.cryo')
    exp_res_lines = [
        "[audit] checkout_scope_closed",
        "[audit] checkout_scope_closed",
        "order1=TX-CRYO-PRO-2|Curitiba|USD|89.96|disc=10%|sig=e276d6992bef",
        "order2=TX-CRYO-PRO-2|PICKUP-STORE|BRL|89.96|disc=10%|sig=e276d6992bef",
        "unique_count=6|chunks=3|first=5|rest_len=6",
    ]
    exp_res = "\n".join(exp_res_lines)
    for bk in ('pyro', 'node', 'python'):
        rc, out, err = run_cryo(ex_res, bk)
        check(f"resilient_workflow.cryo ({bk})", rc == 0 and out == exp_res,
              f"rc={rc} out={out!r} err={err!r}")

    # ── 7. AI & .pyro Agent Examples (3/3) ───────────────────
    print("[20.7] AI & .pyro agent examples")
    pyrovm_exe = os.path.join(ROOT, 'build', 'pyrovm.exe' if os.name == 'nt' else 'pyrovm')
    native_exe = _builder.build_native_cli()

    # 7a. pyro_ai_inspector_agent.cryo
    sample_plugin_src = write_src(tmp, 'calc_plugin.cryo', '''
pub fn add(int a, int b) -> int ={ return a + b; }
print("plugin_loaded");
''')
    sample_plugin_pyro = os.path.join(tmp, 'calc_plugin.pyro')
    inspector_pyro = os.path.join(tmp, 'inspector.pyro')
    r1 = subprocess.run([sys.executable, CRYOC, sample_plugin_src, '--backend', 'pyro', '-o', sample_plugin_pyro],
                        capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    r2 = subprocess.run([sys.executable, CRYOC,
                         os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'pyro_ai_inspector_agent.cryo'),
                         '--backend', 'pyro', '-o', inspector_pyro],
                        capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    check("compile pyro_ai_inspector_agent.cryo", r1.returncode == 0 and r2.returncode == 0,
          f"{r1.stderr} {r2.stderr}")
    r_insp = subprocess.run([pyrovm_exe, inspector_pyro, sample_plugin_pyro, 'add', '19', '23'],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    insp_lines = [ln for ln in (r_insp.stdout or '').replace('\r\n', '\n').splitlines() if ln.strip()]
    insp_map = {}
    for ln in insp_lines:
        if '=' in ln:
            k, v = ln.split('=', 1)
            insp_map[k] = v
    tools_ok = False
    try:
        tools_parsed = json.loads(insp_map.get('tools', '[]'))
        tools_ok = any(t.get('function', {}).get('name') == 'add' for t in tools_parsed)
    except Exception:
        tools_ok = False
    check("pyro_ai_inspector_agent.cryo audit + tools + safe_call",
          r_insp.returncode == 0
          and 'risk=low|policy=ALLOW_DIRECT' in insp_lines
          and tools_ok
          and 'call_ok=true|result=42|err=' in insp_lines,
          f"rc={r_insp.returncode} lines={insp_lines!r} err={r_insp.stderr!r}")

    # 7b. multi_agent_orchestrator.cryo — offline fallback + LIVE mock LLM server!
    ex_multi = os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'multi_agent_orchestrator.cryo')
    rc_off, out_off, err_off = run_cryo(ex_multi, 'go', env_overrides={'CRYO_LLM_URL': None, 'CRYO_LLM_KEY': None})
    check("multi_agent_orchestrator.cryo (offline fallback)",
          rc_off == 0
          and 'schema_has_score=true' in out_off
          and 'tools_has_calc=true' in out_off
          and 'skill_loaded=true' in out_off
          and 'local_risk_score=50' in out_off
          and 'agent_arch=FALLBACK:no_endpoint' in out_off
          and 'agent_sec=FALLBACK:no_endpoint' in out_off,
          f"rc={rc_off} out={out_off!r} err={err_off!r}")

    with _MockLLMServer() as mock_llm:
        rc_live, out_live, err_live = run_cryo(
            ex_multi, 'go',
            env_overrides={'CRYO_LLM_URL': mock_llm.url, 'CRYO_LLM_KEY': 'test-key'}
        )
        check("multi_agent_orchestrator.cryo (LIVE mock OpenAI HTTP + concurrent spawn/await)",
              rc_live == 0
              and len(mock_llm.requests) == 2
              and 'agent_arch=LLM_OK:vm_boundaries_clean' in out_live
              and 'agent_sec=LLM_OK:sandbox_invariants_ok' in out_live,
              f"rc={rc_live} reqs={len(mock_llm.requests)} out={out_live!r} err={err_live!r}")

    # 7c. ai_code_sandbox_runner.cryo
    sandbox_pyro = os.path.join(tmp, 'ai_sandbox_runner.pyro')
    r_sb_c = subprocess.run([sys.executable, CRYOC,
                             os.path.join(ROOT, 'Cryo', 'examples', 'ai', 'ai_code_sandbox_runner.cryo'),
                             '--backend', 'pyro', '-o', sandbox_pyro],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    work_sub = os.path.join(tmp, 'sb_work')
    os.makedirs(work_sub, exist_ok=True)
    r_sb_r = subprocess.run([pyrovm_exe, sandbox_pyro, native_exe, work_sub],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=60)
    sb_out = (r_sb_r.stdout or '').replace('\r\n', '\n').strip()
    check("ai_code_sandbox_runner.cryo (native compile + audit + forced sandbox)",
          r_sb_c.returncode == 0
          and r_sb_r.returncode == 0
          and sb_out == "safe=true|risk=low|out=55\nunsafe=false|risk=high|blocked=true|file_absent=true",
          f"compile_rc={r_sb_c.returncode} run_rc={r_sb_r.returncode} out={sb_out!r} err={r_sb_r.stderr!r}")

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nPhase 20 summary: {_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
