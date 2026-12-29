#!/usr/bin/env python3
# ============================================================
#  Phase 21 — Multi-Threading Optimizations & Native Graphics /
#             Game Engine Runtime (Natives 97-119)
# ============================================================
import os
import shutil
import statistics
import struct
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


def run_cryo(src_path: str, backend: str = 'pyro', extra_args=None):
    cmd = [sys.executable, CRYOC, src_path, '--backend', backend, '--run']
    if extra_args:
        cmd.extend(extra_args)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                       cwd=ROOT, timeout=90)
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


tmp = tempfile.mkdtemp(prefix='cryo_p21_')
try:
    # ── 1. Hardware Trig & Monotonic Microsecond Clock (97-103) ──
    print("[21.1] Trig math (97-102) & monotonic_us (103)")
    p_trig = write_src(tmp, 'trig_clock.cryo', '''
number s0 = sin(0.0);
number c0 = cos(0.0);
number s90 = sin(1.5707963267948966);
number a45 = atan2(1.0, 1.0);
number e1 = exp(1.0);
number l1 = log(e1);
number t0 = tan(0.0);
int u0 = monotonic_us();
int u1 = monotonic_us();
print(to_string(round(s0 * 1000.0)) + "|" + to_string(round(c0 * 1000.0))
    + "|" + to_string(round(s90 * 1000.0)) + "|" + to_string(round(a45 * 1000.0))
    + "|" + to_string(round(e1 * 1000.0)) + "|" + to_string(round(l1 * 1000.0))
    + "|" + to_string(round(t0 * 1000.0)) + "|mono=" + to_string(u1 >= u0));
''')
    exp_trig = "0|1000|1000|785|2718|1000|0|mono=true"
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_trig, bk)
        check(f"trig + monotonic_us ({bk})", rc == 0 and out == exp_trig,
              f"rc={rc} out={out!r} err={err!r}")

    # ── 2. Zero-Copy Shared Typed Float Buffers (104-108) ──
    print("[21.2] Zero-copy fbuf_* across backends & OS threads")
    p_fbuf = write_src(tmp, 'fbuf_basic.cryo', '''
int b = fbuf_new(8);
fbuf_set(b, 0, 1.5);
fbuf_set(b, 3, -42.25);
fbuf_set(b, 7, 99.0);
fbuf_set(b, 99, 123.0);
print(to_string(fbuf_len(b)) + "|" + to_string(fbuf_get(b, 0)) + "|" + to_string(fbuf_get(b, 3)) + "|" + to_string(fbuf_get(b, 99)));
fbuf_free(b);
print("after_free=" + to_string(fbuf_len(b)));
''')
    exp_fbuf = "8|1.5|-42.25|0\nafter_free=0"
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_fbuf, bk)
        check(f"fbuf_new/get/set/len/free ({bk})", rc == 0 and out == exp_fbuf,
              f"rc={rc} out={out!r} err={err!r}")

    # Multi-threaded zero-copy parallel fbuf write + chunked work stealing + barrier
    threads_lib = os.path.join(ROOT, 'Cryo', 'lib', 'threads.cryo').replace('\\', '/')
    p_mt_fbuf = write_src(tmp, 'mt_fbuf_barrier.cryo', f'''
import "{threads_lib}"

int n = 4000;
int buf = fbuf_new(n);
int done = parallel_for_chunked(n, 4, 250, (int s, int e) => {{
    int i = s;
    while (i < e) {{
        fbuf_set(buf, i, to_number(i * 2 + 1));
        i = i + 1;
    }}
    return e - s;
}});
number sum = 0.0;
int k = 0;
while (k < n) {{ sum = sum + fbuf_get(buf, k); k = k + 1; }}
fbuf_free(buf);

// Reusable 2-phase synchronization barrier across 4 OS threads
int[] bar = barrier_new(4);
int phase1_sum = atomic_new(0);
int phase2_ok = atomic_new(0);
int[] tids = [];
int w = 0;
while (w < 4) {{
    tids.push(thread_spawn(() => {{
        atomic_add(phase1_sum, 10);
        int g1 = barrier_wait(bar);
        // After barrier 1, all 4 threads MUST see phase1_sum == 40
        if (atomic_load(phase1_sum) == 40 && g1 == 1) {{
            atomic_add(phase2_ok, 1);
        }}
        int g2 = barrier_wait(bar);
        return g2;
    }}));
    w = w + 1;
}}
any[] gens = thread_join_all(tids);
print("done=" + to_string(done) + "|sum=" + to_string(to_int(sum))
    + "|p2=" + to_string(atomic_load(phase2_ok)) + "|g2=" + to_string(to_int(gens[0])));
''')
    # Sum of (2i+1) for i=0..3999 = 4000^2 = 16000000
    exp_mt = "done=4000|sum=16000000|p2=4|g2=2"
    for bk in ('pyro', 'go'):
        rc, out, err = run_cryo(p_mt_fbuf, bk)
        check(f"zero-copy parallel fbuf + chunked + 2-phase barrier ({bk})",
              rc == 0 and out == exp_mt, f"rc={rc} out={out!r} err={err!r}")

    # ── 3. Native Accelerated Surface, 3D Z-Buffer, Alpha Blend, Blit & BMP (109-119) ──
    print("[21.3] Native surf_* 2D/3D Z-buffer, alpha blend, blit & BMP")
    for bk in ('pyro', 'go', 'node', 'python'):
        bmp_path = os.path.join(tmp, f'test_{bk}.bmp').replace('\\', '/')
        p_surf = write_src(tmp, f'surf_{bk}.cryo', f'''
int s = surf_new(64, 64);
surf_clear(s, rgb(10, 20, 30));

// 1. Alpha blending over opaque background (50% red over (10,20,30))
surf_rect(s, 0, 0, 10, 10, rgba(255, 0, 0, 128));
int blended = surf_get(s, 5, 5);

// 2. 3D Z-buffer occlusion test: draw NEAR green triangle FIRST (z=1.0),
//    then FAR red triangle SECOND (z=5.0) overlapping center (32,32).
//    Z-buffer MUST keep green on top!
surf_tri(s, [20.0, 20.0, 1.0, 44.0, 20.0, 1.0, 32.0, 44.0, 1.0], rgb(0, 255, 0));
surf_tri(s, [16.0, 16.0, 5.0, 48.0, 16.0, 5.0, 32.0, 48.0, 5.0], rgb(255, 0, 0));
int z_winner = surf_get(s, 32, 28);

// 3. Draw line, circle, and alpha-blended sprite blit
surf_line(s, 0, 60, 63, 60, rgb(255, 255, 0));
surf_circle(s, 52, 12, 6, rgb(0, 128, 255));
int spr = surf_new(4, 4);
surf_clear(spr, rgba(0, 0, 0, 0));
surf_rect(spr, 1, 1, 2, 2, rgb(255, 255, 255));
surf_blit(s, spr, 4, 40);
int blit_bg = surf_get(s, 4, 40);
int blit_fg = surf_get(s, 5, 41);
int line_px = surf_get(s, 10, 60);

bool ok = surf_save_bmp(s, "{bmp_path}");
surf_free(spr);
surf_free(s);
print("blend=" + to_string(color_r(blended)) + "," + to_string(color_g(blended)) + "," + to_string(color_b(blended))
    + "|zwin=" + to_string(color_r(z_winner)) + "," + to_string(color_g(z_winner)) + "," + to_string(color_b(z_winner))
    + "|line=" + to_string(color_r(line_px))
    + "|blit=" + to_string(color_r(blit_bg)) + ":" + to_string(color_r(blit_fg))
    + "|bmp=" + to_string(ok));
''')
        rc, out, err = run_cryo(p_surf, bk)
        bmp_valid = False
        if os.path.isfile(bmp_path):
            with open(bmp_path, 'rb') as f:
                hdr = f.read(54)
            if len(hdr) == 54 and hdr[:2] == b'BM':
                bw, bh, bpp = struct.unpack_from('<IIH', hdr, 18)[0], struct.unpack_from('<IIH', hdr, 22)[0], struct.unpack_from('<H', hdr, 28)[0]
                bmp_valid = (bw == 64 and bh == 64 and bpp == 24)
        # blend: (255*128 + 10*127 + 127)//255 = 133, g=(0+20*127+127)//255=10, b=(0+30*127+127)//255=15
        exp_surf = "blend=133,10,15|zwin=0,255,0|line=255|blit=10:255|bmp=true"
        check(f"surf 2D/3D z-buffer + blend + blit + BMP ({bk})",
              rc == 0 and out == exp_surf and bmp_valid,
              f"rc={rc} out={out!r} bmp_valid={bmp_valid} err={err!r}")

    # ── 4. Sandbox blocks surf_save_bmp on pyro / go / node / python ──
    print("[21.4] Sandbox enforcement on surf_save_bmp")
    sb_bmp = os.path.join(tmp, 'forbidden.bmp').replace('\\', '/')
    p_sb = write_src(tmp, 'sb_bmp.cryo', f'''
int s = surf_new(8, 8);
surf_save_bmp(s, "{sb_bmp}");
print("SHOULD_NOT_REACH");
''')
    for bk in ('pyro', 'go', 'node', 'python'):
        rc, out, err = run_cryo(p_sb, bk, extra_args=['--sandbox'])
        blocked = (not os.path.exists(sb_bmp)) and ('SHOULD_NOT_REACH' not in out) and ('Sandbox' in err or 'Sandbox' in out or rc != 0)
        check(f"surf_save_bmp blocked under --sandbox ({bk})", blocked,
              f"rc={rc} out={out!r} err={err!r}")

    # ── 5. Parallel Tile Rendering onto Shared Surface (pyro + go) ──
    print("[21.5] Multi-core parallel_tiles rendering directly into shared surf_*")
    p_tiles = write_src(tmp, 'parallel_tiles_demo.cryo', f'''
import "{threads_lib}"
int s = surf_new(64, 64);
int rows = parallel_tiles(64, 4, (int y0, int y1) => {{
    int y = y0;
    while (y < y1) {{
        surf_rect(s, 0, y, 64, 1, rgb(y * 3, 100, 200));
        y = y + 1;
    }}
    return y1 - y0;
}});
int p0 = surf_get(s, 10, 0);
int p31 = surf_get(s, 10, 31);
int p63 = surf_get(s, 10, 63);
surf_free(s);
print("rows=" + to_string(rows) + "|r=" + to_string(color_r(p0)) + "," + to_string(color_r(p31)) + "," + to_string(color_r(p63)));
''')
    exp_tiles = "rows=64|r=0,93,189"
    for bk in ('pyro', 'go'):
        rc, out, err = run_cryo(p_tiles, bk)
        check(f"parallel_tiles shared surf ({bk})", rc == 0 and out == exp_tiles,
              f"rc={rc} out={out!r} err={err!r}")

    # ── 6. Full Game Engine Showcase Demo (pyro & go) ──
    print("[21.6] Advanced game_engine_demo.cryo end-to-end")
    demo_src = os.path.join(ROOT, 'Cryo', 'examples', 'advanced', 'game_engine_demo.cryo')
    pyrovm_exe = os.path.join(ROOT, 'build', 'pyrovm.exe' if os.name == 'nt' else 'pyrovm')
    demo_pyro = os.path.join(tmp, 'game_engine_demo.pyro')
    demo_bmp = os.path.join(tmp, 'demo_frame.bmp')
    r_c = subprocess.run([sys.executable, CRYOC, demo_src, '--backend', 'pyro', '-o', demo_pyro],
                         capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    r_r = subprocess.run([pyrovm_exe, demo_pyro, demo_bmp],
                         capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
    demo_out = (r_r.stdout or '').replace('\r\n', '\n').strip()
    bmp_ok = False
    if os.path.isfile(demo_bmp):
        with open(demo_bmp, 'rb') as f:
            hdr = f.read(54)
        if len(hdr) == 54 and hdr[:2] == b'BM':
            bw = struct.unpack_from('<I', hdr, 18)[0]
            bh = struct.unpack_from('<I', hdr, 22)[0]
            bmp_ok = (bw == 320 and bh == 200 and os.path.getsize(demo_bmp) == 54 + 320 * 3 * 200)
    check("game_engine_demo.cryo (pyro + 320x200 BMP)",
          r_c.returncode == 0 and r_r.returncode == 0 and bmp_ok
          and 'ecs_updated=1000' in demo_out
          and 'rows_shaded=200' in demo_out
          and 'center_px_nonzero=true' in demo_out
          and 'bmp_saved=true' in demo_out,
          f"c={r_c.returncode} r={r_r.returncode} bmp_ok={bmp_ok} out={demo_out!r} err={r_r.stderr!r}")

    # Also verify C# Pyro VM executes game_engine_demo.pyro cleanly!
    cs_dll = os.path.join(ROOT, 'Pyro', 'vm', 'csharp', 'bin', 'Debug', 'net8.0', 'pyrovm_cs.dll')
    if shutil.which('dotnet') and os.path.isfile(cs_dll):
        demo_bmp_cs = os.path.join(tmp, 'demo_frame_cs.bmp')
        r_cs = subprocess.run(['dotnet', cs_dll, demo_pyro, demo_bmp_cs],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        cs_out = (r_cs.stdout or '').replace('\r\n', '\n').strip()
        check("game_engine_demo.cryo (C# Pyro VM parity)",
              r_cs.returncode == 0 and 'ecs_updated=1000' in cs_out and 'bmp_saved=true' in cs_out and os.path.isfile(demo_bmp_cs),
              f"rc={r_cs.returncode} out={cs_out!r} err={r_cs.stderr!r}")

    # ── 7. Controlled Speedup Benchmark (Pyro VM: Native surf_* vs Bytecode fb_*) ──
    print("[21.7] Controlled performance check (native surf_* vs bytecode fb_*)")
    p_bench = write_src(tmp, 'gfx_bench.cryo', f'''
import "{threads_lib}"
// Baseline A: pure bytecode fb_new + fb_rect (64x64, 15 frames)
int t_a0 = monotonic_us();
int f = 0;
while (f < 15) {{
    int[] old_fb = fb_new(64, 64, rgb(0, 0, 0));
    fb_rect(old_fb, 64, 4, 4, 56, 56, rgb(255, 80, 40));
    f = f + 1;
}}
int dt_old = monotonic_us() - t_a0;

// Native B: accelerated surf_new + surf_rect (64x64, 15 frames)
int t_b0 = monotonic_us();
int s = surf_new(64, 64);
f = 0;
while (f < 15) {{
    surf_clear(s, rgb(0, 0, 0));
    surf_rect(s, 4, 4, 56, 56, rgb(255, 80, 40));
    f = f + 1;
}}
surf_free(s);
int dt_new = monotonic_us() - t_b0;

// Multi-thread C: per-item atomic parallel_for vs chunked parallel_for_chunked (15000 items)
int t_c0 = monotonic_us();
parallel_for(15000, 4, (int i) => {{ return i * 3; }});
int dt_pfor = monotonic_us() - t_c0;

int t_d0 = monotonic_us();
parallel_for_chunked(15000, 4, 1000, (int st, int en) => {{
    int x = st;
    int acc = 0;
    while (x < en) {{ acc = acc + x * 3; x = x + 1; }}
    return en - st;
}});
int dt_chunk = monotonic_us() - t_d0;

print("gfx_old_us=" + to_string(dt_old) + "|gfx_new_us=" + to_string(dt_new)
    + "|mt_pfor_us=" + to_string(dt_pfor) + "|mt_chunk_us=" + to_string(dt_chunk));
''')
    bench_pyro = os.path.join(tmp, 'gfx_bench.pyro')
    subprocess.run([sys.executable, CRYOC, p_bench, '--backend', 'pyro', '-o', bench_pyro],
                   capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30, check=True)
    old_us, new_us, pfor_us, chunk_us = [], [], [], []
    for _ in range(5):
        rb = subprocess.run([pyrovm_exe, bench_pyro], capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=ROOT, timeout=30)
        line = rb.stdout.strip().splitlines()[-1]
        kv = dict(part.split('=', 1) for part in line.split('|'))
        old_us.append(int(kv['gfx_old_us']))
        new_us.append(int(kv['gfx_new_us']))
        pfor_us.append(int(kv['mt_pfor_us']))
        chunk_us.append(int(kv['mt_chunk_us']))
    m_old, m_new = statistics.median(old_us), statistics.median(new_us)
    m_pfor, m_chunk = statistics.median(pfor_us), statistics.median(chunk_us)
    gfx_speedup = m_old / max(1, m_new)
    mt_speedup = m_pfor / max(1, m_chunk)
    print(f"  bench gfx:   bytecode fb_rect={m_old:.0f}us vs native surf_rect={m_new:.0f}us ({gfx_speedup:.1f}x faster)")
    print(f"  bench mt:    per-item parallel_for={m_pfor:.0f}us vs parallel_for_chunked={m_chunk:.0f}us ({mt_speedup:.1f}x faster)")
    check("native surf_rect is >10x faster than bytecode fb_rect", gfx_speedup > 10.0,
          f"speedup={gfx_speedup:.2f}x")
    check("parallel_for_chunked is >3x faster than per-item parallel_for", mt_speedup > 3.0,
          f"speedup={mt_speedup:.2f}x")

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nPhase 21 summary: {_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
