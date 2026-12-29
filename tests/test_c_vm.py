#!/usr/bin/env python3
# ============================================================
#  Burnout — Go VM vs C VM Parity Test (Pyro)
# ============================================================
import glob
import hashlib as _hashlib
import os
import sys
import subprocess
import tempfile

try:
    sys.stdout.reconfigure(encoding='utf-8')
except AttributeError:
    pass

_here = os.path.dirname(os.path.abspath(__file__))   # Burnout/tests/
_root = os.path.dirname(os.path.dirname(_here))       # project root

CRYO_EXAMPLES = os.path.join(_root, "Cryo", "examples")
CRYOC = os.path.join(_root, "Burnout", "cryoc.py")
GO_VM = os.path.join(_root, "Pyro", "vm", "pyrovm_go.exe")

C_VM_BIN = os.path.join(_root, "Pyro", "vm", "pyrovm.exe")
_SRC = [os.path.join(_root, "Pyro", "vm", "main.c"),
        os.path.join(_root, "Pyro", "vm", "pyro_runtime.c")]
# pyro_runtime.c uses sockets for http_serve(), so Windows links winsock too.
_SYSLIBS = ["-lm"] + (["-lws2_32"] if sys.platform == "win32" else [])

def _c_vm_build_cmd():
    """Pick a C toolchain: gcc/clang if on PATH, else MSVC via vcvars.

    Both compilers are told to read the sources as UTF-8, so the accented
    error messages stay byte-identical to the Go VM's — essential for the
    stderr parity checks below. Returns (cmd, use_shell) or None.
    """
    import shutil
    for cc in ("gcc", "clang", "cc"):
        if shutil.which(cc):
            return ([cc, "-O2", "-std=c11", "-finput-charset=UTF-8",
                     "-fexec-charset=UTF-8", "-o", C_VM_BIN] + _SRC + _SYSLIBS, False)
    for vc in (r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
               r"C:\Program Files (x86)\Microsoft Visual Studio\2019\Community\VC\Auxiliary\Build\vcvars64.bat"):
        if os.path.exists(vc):
            return (f'call "{vc}" && cl /O2 /utf-8 /Fe:{C_VM_BIN} ' + " ".join(_SRC) + ' ws2_32.lib', True)
    return None

def compile_c_vm():
    print("Compiling Go VM...")
    # all of them: 11.25 put the debugger and profiler in their own .go files
    go_build = ["go", "build", "-o", GO_VM] + sorted(
        glob.glob(os.path.join(_root, "Pyro", "vm", "*.go")))
    res_go = subprocess.run(go_build, capture_output=True, text=True, encoding='utf-8', errors='replace',
                            cwd=os.path.join(_root, "Pyro", "vm"))    # where go.mod is
    if res_go.returncode != 0:
        print("Go VM compilation error:")
        print(res_go.stderr)
        sys.exit(1)

    built = _c_vm_build_cmd()
    if built is None:
        print("No C toolchain (gcc/clang/cl) found — C VM parity test skipped.")
        sys.exit(0)
    cmd, use_shell = built
    print(f"Compiling C VM ({cmd if use_shell else cmd[0]})...")
    res = subprocess.run(cmd, shell=use_shell, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if res.returncode != 0:
        print("C VM compilation error:")
        print(res.stdout)
        print(res.stderr)
        sys.exit(1)
    print("VMs compiled successfully!")

def run_command(args, stdin=""):
    try:
        res = subprocess.run(args, input=stdin, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired:
        return -999, "", "Timeout"

def test_parity():
    compile_c_vm()
    
    examples = sorted([f for f in os.listdir(CRYO_EXAMPLES) if f.startswith("example_") and f.endswith(".cryo")])
    
    passed = 0
    failed = 0
    skipped = 0
    
    # Additionally, we could temporarily disable the network if we didn't want to test real HTTP,
    # but both the Go VM and the C VM must make an identical request.
    
    for filename in examples:
        filepath = os.path.join(CRYO_EXAMPLES, filename)
        
        # We test whether the file is compilable with the pyro backend
        with tempfile.NamedTemporaryFile(suffix=".pyro", delete=False) as tmp:
            tmp_pyro = tmp.name
        
        # Compile using cryoc.py
        comp_args = [sys.executable, CRYOC, filepath, "--backend", "pyro", "-o", tmp_pyro, "--no-banner"]
        c_code, c_out, c_err = run_command(comp_args)
        
        if c_code != 0:
            # An example the pyro backend does not accept cannot be compared
            # between the two VMs, so it is skipped — but it SAYS SO, with the
            # reason. This branch used to be silent, and 17 of this suite's 19
            # skips came through it: a compile regression in any of those
            # examples would have looked exactly like a green run.
            #
            # That is the same failure mode that hid a segfault in the C
            # backend's string index for an entire phase — test_parity skipped
            # the `c` backend because no local gcc worked, and reported it as a
            # count. A skip nobody can read is indistinguishable from a pass.
            _why = (c_err or c_out or '').strip().splitlines()
            _why = next((l.strip() for l in _why if l.strip()), '(no message)')
            print(f"Skipping {filename} (pyro backend refused: {_why[:120]})")
            skipped += 1
            os.remove(tmp_pyro)
            continue

        # 12.5 — the scheduler is the GO VM's. The C VM refuses spawn/await
        # with a clear message rather than mis-running it, so an example that
        # uses them is a documented gap and not a parity failure. Skipped by
        # what the SOURCE uses rather than by filename, so a second concurrent
        # example does not have to be remembered here.
        #
        # This is a skip, not a silenced diff: everything else in the file is
        # still compared, and if the C VM ever grows a scheduler the two will
        # be compared here again by deleting these five lines.
        _src = open(filepath, encoding="utf-8", errors="replace").read()
        if "spawn" in _src or "await" in _src:
            print(f"Skipping {filename} (spawn/await: the C VM has no scheduler, 12.5)")
            skipped += 1
            os.remove(tmp_pyro)
            continue

        print(f"Testing {filename}...")
        
        # Run on the Go VM
        go_args = [GO_VM, tmp_pyro]
        go_code, go_out, go_err = run_command(go_args)
        
        # Run on the C VM
        C_VM = os.path.join(_root, "Pyro", "vm", "pyrovm.exe")
        c_args = [C_VM, tmp_pyro]
        cvm_code, cvm_out, cvm_err = run_command(c_args)
        
        # polyglot_exec() runs other languages' toolchains, which the C VM
        # refuses by name. That refusal is the documented answer, not a parity
        # failure; anything else it prints is still compared.
        if "polyglot_exec" in (cvm_err or "") and "requires the" in cvm_err:
            print(f"Skipping {filename} (polyglot_exec: refused by the C VM)")
            skipped += 1
            os.remove(tmp_pyro)
            continue

        # Clean up temp file
        try:
            os.remove(tmp_pyro)
        except OSError:
            pass
            
        # Compare outputs
        # The 'go run' output may include some warnings or go-compiling messages, so
        # we must filter them or ensure stderr is clean.
        # In the Go VM case, if run directly from main.go, the output is clean.
        
        # Normalize line breaks
        go_out_norm = go_out.replace("\r\n", "\n")
        cvm_out_norm = cvm_out.replace("\r\n", "\n")
        
        go_err_norm = go_err.replace("\r\n", "\n").strip()
        cvm_err_norm = cvm_err.replace("\r\n", "\n").strip()
        
        # for stderr-comparison purposes, the Go compiler may put warnings or messages on stderr if go run recompiles.
        # but the stderr of the running program itself must be compared.

        # Let's check whether the standard outputs are identical
        if go_code != cvm_code or go_out_norm != cvm_out_norm:
            print(f"[FAIL] Parity failure in {filename}")
            print(f"Exit Codes: Go={go_code}, C={cvm_code}")
            if go_out_norm != cvm_out_norm:
                print("--- Output Go ---")
                print(repr(go_out_norm))
                print("--- Output C ---")
                print(repr(cvm_out_norm))
            if go_err_norm != cvm_err_norm:
                print("--- Stderr Go ---")
                print(repr(go_err_norm))
                print("--- Stderr C ---")
                print(repr(cvm_err_norm))
            failed += 1
        else:
            print(f"[OK] {filename} ok")
            passed += 1
            
    # ── ABORT parity (stdout + stderr + exit code) ─────────
    # Programs that abort must produce identical messages/stack traces
    # in both VMs — the loop above only covers clean executions.
    C_VM = os.path.join(_root, "Pyro", "vm", "pyrovm.exe")
    # 30 chained locals, built rather than written out: the count is the whole
    # point and thirty near-identical declarations would bury it. Each depends
    # on the one before so the optimizer cannot drop them — a first attempt used
    # twenty independent `int vN = N;` and the optimizer folded every one away,
    # leaving locals=1 and a program that proved nothing.
    _deep_locals = ("fn deep(int n) -> int ={ int v0 = n; "
                    + " ".join(f"int v{i} = v{i-1} + 1;" for i in range(1, 30))
                    + " if (n <= 0) { return 0; } "
                      "return 1 + deep(n - 1) + (v29 - v29); } "
                      "print(deep(100000));")
    aborts = [
        ("div-zero",     'int x = 10; int y = 0; print(x / y);', []),
        ("array-oob",    'int[] a = [1, 2]; print(a[5]);', []),
        ("array-set-oob",'int[] a = [1, 2]; a[5] = 9;', []),
        ("string-oob",   'string s = "hi"; print(s[9]);', []),
        ("uncaught",     'throw("boom");', []),
        ("unwrap-null",  'int? x = null; int y = x!; print(y);', []),
        ("assert-fail",  'assert(1 == 2, "nope");', []),
        ("sandbox-http", 'string b = http_get("http://127.0.0.1:9/x"); print(b);', ["--sandbox"]),
        # try/catch: the captured value must be identical in both VMs
        ("catch-throw",  'try { throw("x"); } catch (string e) { print("cap: " + e); }', []),
        ("catch-assert", 'try { assert(false, "boom"); } catch (string e) { print(e); }', []),
        ("catch-unwrap", 'try { int? z = null; int y = z!; print(y); } catch (string e) { print(e); }', []),
        # Runaway recursion (13.4 / 14.1). Written for 14.1's parity test and
        # it FAILED, on a real divergence: the C VM bounds the CALL stack and
        # the Go VM did not bound it at all.
        #
        #   C VM   `static Frame frames[4096]` (main.c:57) guarded at
        #          `fp > 4094` (main.c:574, main.c:632) ->
        #          "call stack overflow (runaway recursion?)" at 4095 frames
        #   Go VM  had NO call-stack guard; `frames` was an unbounded append,
        #          so it ran on to the VALUE stack ceiling and aborted at
        #          65531 frames with "value stack overflow" instead.
        #
        # A different message, a 16x different depth, and traces of ~4095 vs
        # 65531 lines — which this suite compares byte for byte.
        #
        # FIXED in the Go VM (main.go): checkFrames/checkHandlers now mirror
        # main.c's two guards, in main.c's `> max-2` shape so both engines
        # abort while pushing the SAME call and print the same number of trace
        # lines. Measured on the Go side afterwards: 4095 frames, exit 1,
        # "malformed .pyro: call stack overflow (runaway recursion?)" — the C
        # VM's exact wording.
        #
        # The C side of this row is still UNVERIFIED: there is no C toolchain
        # on the machine it was written on, so the 4095 above is derived by
        # reading main.c's guard, not by running it. That is precisely what
        # 14.1's CI exists to settle, and this row is one of the things it
        # settles.
        ("deep-recursion", 'fn deep(int n) -> int ={ if (n <= 0) { return 0; } '
                           'return 1 + deep(n - 1); } print(deep(100000));', []),
        # The same recursion with 31 slots per frame, which trips a DIFFERENT
        # limit — and one that, until this was written, existed in neither VM.
        #
        # The C VM carves every frame's locals out of one
        # `static Value locals_stack[65536]` (main.c:63) and bounded none of the
        # writes. Capping the frame stack at 4095 is what made this reachable:
        # 4095 frames only fit inside 65536 slots while a frame stays under ~16
        # locals, and a function with 31 puts `next_base` past the end at ~2114
        # deep. Not malformed bytecode — an ordinary recursive function with
        # thirty variables, silently writing past a static array.
        #
        # Both VMs now check before the writes, at `base + nlocals > 65534`, and
        # before their frame guard, so whichever limit a recursion reaches first
        # is the one that reports. Go measured afterwards: 2115 frames, exit 1,
        # "malformed .pyro: locals stack overflow (runaway recursion?)". The C
        # side is again derived from main.c rather than run, which is what 14.1's
        # runner is for.
        ("deep-recursion-locals", _deep_locals, []),
    ]
    print("\n-- abort parity (stdout+stderr+exit) --")
    for name, src, extra in aborts:
        with tempfile.NamedTemporaryFile(suffix=".cryo", delete=False, mode="w", encoding="utf-8") as tc:
            tc.write(src); src_path = tc.name
        with tempfile.NamedTemporaryFile(suffix=".pyro", delete=False) as tp:
            pyro_path = tp.name
        comp = [sys.executable, CRYOC, src_path, "--backend", "pyro", "-o", pyro_path, "--no-banner"] + extra
        rc, _o, _e = run_command(comp)
        if rc != 0:
            print(f"[FAIL] abort '{name}': did not compile to pyro: {_e.strip()[:120]}")
            failed += 1
            for p in (src_path, pyro_path):
                try: os.remove(p)
                except OSError: pass
            continue
        gc, go_o, go_e = run_command([GO_VM, pyro_path])
        cc, c_o, c_e = run_command([C_VM, pyro_path])
        for p in (src_path, pyro_path):
            try: os.remove(p)
            except OSError: pass
        go_o, c_o = go_o.replace("\r\n","\n"), c_o.replace("\r\n","\n")
        go_e, c_e = go_e.replace("\r\n","\n").strip(), c_e.replace("\r\n","\n").strip()
        if gc == cc and go_o == c_o and go_e == c_e:
            print(f"[OK] abort '{name}' (exit={cc})")
            passed += 1
        else:
            print(f"[FAIL] abort '{name}'")
            print(f"  exit: Go={gc} C={cc}")
            if go_o != c_o: print(f"  stdout Go={go_o!r} C={c_o!r}")
            if go_e != c_e: print(f"  stderr Go={go_e!r}\n         C={c_e!r}")
            failed += 1

    # ── write_bytes primitive parity (binary I/O) ─────────
    print("\n-- write_bytes parity (identical bytes written) --")
    wb_out = os.path.join(tempfile.gettempdir(), "pyro_wb_parity.bin").replace("\\", "/")
    wb_vals = [80, 89, 82, 79, 1, 2, 3, 255, 0, 10]
    wb_expected = bytes(wb_vals)
    wb_src = ('int[] b = [' + ",".join(str(v) for v in wb_vals) + ']; '
              'bool ok = write_bytes("' + wb_out + '", b); print(ok);')
    with tempfile.NamedTemporaryFile(suffix=".cryo", delete=False, mode="w", encoding="utf-8") as tc:
        tc.write(wb_src); wb_cryo = tc.name
    with tempfile.NamedTemporaryFile(suffix=".pyro", delete=False) as tp:
        wb_pyro = tp.name
    rc, _o, _e = run_command([sys.executable, CRYOC, wb_cryo, "--backend", "pyro",
                              "-o", wb_pyro, "--no-banner"])
    def _run_and_read(vm):
        try: os.remove(wb_out)
        except OSError: pass
        code, out, _ = run_command([vm, wb_pyro])
        data = None
        try:
            with open(wb_out, "rb") as fh: data = fh.read()
        except OSError: pass
        return code, out.replace("\r\n", "\n").strip(), data
    if rc != 0:
        print("[FAIL] write_bytes: did not compile to pyro"); failed += 1
    else:
        gcode, gout, gdata = _run_and_read(GO_VM)
        ccode, cout, cdata = _run_and_read(C_VM)
        ok = (gout == cout == "true" and gdata == cdata == wb_expected)
        if ok:
            print(f"[OK] write_bytes writes {len(wb_expected)} identical bytes (Go == C == expected)")
            passed += 1
        else:
            print("[FAIL] write_bytes divergiu")
            print(f"  stdout Go={gout!r} C={cout!r}")
            print(f"  bytes  Go={gdata!r} C={cdata!r} expected={wb_expected!r}")
            failed += 1
    for p in (wb_cryo, wb_pyro):
        try: os.remove(p)
        except OSError: pass

    # ── runtime semantics parity (regressions) ────────────
    # These cover bugs the example programs above did not reach:
    #   * float SUB/DIV/MOD on *variables* (literal-only expressions are
    #     constant-folded by the front-end and never hit the runtime path)
    #   * OP_APPEND popping both operands, so a push inside one branch of an
    #     if leaves both paths at the same stack depth
    #   * indexing an array must retain, or the element is freed in place
    print("\n-- runtime semantics parity --")
    sem = [
        ("float-arith", 'number y = 2.5; number o = 1.0; print(y - o); print(y + o); '
                        'print(y * o); print(y / o); print(y % o); print(0.0 - y); '
                        'print(y - o >= 1.5); print(y - o == 1.5);'),
        ("float-mantissa", 'number o = 1.0; number f = 1.0 - o; int mant = 0; int bit = 0; '
                           'while (bit < 12) { f = f * 2.0; mant = mant << 1; '
                           'if (f >= 1.0) { mant = mant + 1; f = f - 1.0; } bit = bit + 1; } print(mant); '
                           'number g = to_number("1.5") - o; print(g);'),
        ("cond-push",   'int[] a = []; int i = 0; '
                        'while (i < 6) { if (i % 2 == 0) { a.push(i); } else { a.push(i * 10); } i = i + 1; } '
                        'print(len(a)); print(a[0]); print(a[1]); print(a[5]); '
                        'int n = 0; for (int v in a) { n += v; } print(n);'),
        ("index-alias", 'string[] s = []; s.push("keepme"); string first = s[0]; '
                        'string junk = "filler" + to_string(len(s)); '
                        'print(first); print(s[0]); print(len(s));'),
        # Phase 10.4 extended stdlib — clamp/sign/gcd/hypot + starts_with/ends_with/repeat
        ("stdlib-math", 'print(clamp(15, 0, 10)); print(clamp(-3, 0, 10)); print(clamp(5, 0, 10)); '
                        'number cf = clamp(2.5, 0.0, 1.0); print(cf); '
                        'print(sign(0 - 7)); print(sign(0)); print(sign(42)); '
                        'print(gcd(48, 36)); print(gcd(0, 5)); print(gcd(17, 5)); '
                        'print(hypot(3.0, 4.0)); print(hypot(5.0, 12.0));'),
        ("stdlib-string", 'print(starts_with("hello world", "hello")); '
                          'print(ends_with("hello world", "world")); '
                          'print(starts_with("abc", "xyz")); print(ends_with("abc", "")); '
                          'print(repeat("ab", 3)); print(repeat("x", 0)); '
                          'print(repeat("-", 5)); '
                          'print(replace("abc", "", "-")); print(replace("", "", "-"));'),
        # Phase 10.2 stateless collection ops — sort/reverse/slice/index_of
        # Phase 10.6 closures: OP_CLOSURE captures by value into leading locals
        ("closures", 'fn adder(int base) -> fn(int)->int ={ return (int x) => x + base; } '
                     'fn(int)->int a10 = adder(10); fn(int)->int a100 = adder(100); '
                     'print(a10(5)); print(a100(5)); print(a10(1) + a100(1)); '
                     'print(adder(7)(3)); '
                     # two captures, and a captured string
                     'fn mk(int m, string tag) -> fn(int)->string ={ '
                     '  return (int v) => tag + to_string(v * m); } '
                     'fn(int)->string f = mk(3, "n="); print(f(4)); '
                     # each closure keeps its own captured value
                     'print(a10(0)); print(a100(0));'),
        # Phase 10.6 function values: PUSHFN / CALL_VALUE on both engines
        ("funcvalues", 'fn dbl(int x) -> int ={ return x * 2; } '
                       'fn inc(int x) -> int ={ return x + 1; } '
                       'fn apply(fn(int)->int f, int v) -> int ={ return f(v); } '
                       'fn twice(fn(int)->int f, int v) -> int ={ return f(f(v)); } '
                       'print(apply(dbl, 21)); print(apply(inc, 41)); '
                       'print(twice(dbl, 3)); print(twice((int x) => x + 5, 10)); '
                       'fn(int)->int g = dbl; print(g(50)); '
                       'g = (int x) => x - 1; print(g(50)); '
                       'fn pick(bool b) -> fn(int)->int ={ if (b) { return dbl; } return inc; } '
                       'fn(int)->int c1 = pick(true); print(c1(10)); '
                       'c1 = pick(false); print(c1(10)); '
                       # 10.10: chained call on the returned function value
                       'print(pick(true)(10)); print(pick(false)(10)); '
                       'print(apply(pick(true), 4));',
                       # expected values, so a bug shared by both engines fails
                       "42\n42\n12\n20\n100\n49\n20\n11\n20\n11\n8"),
        # ISSUES/17: an EMPTY needle. The C runtime used to special-case
        # old_len == 0 and hand the input straight back (to dodge the infinite
        # loop strstr(p, "") invites), where the Go VM inserted the replacement
        # at every boundary. Both engines answered confidently and differently,
        # so this carries the expected VALUE — Go == C would have passed on the
        # old code too, had the C side been the one copied.
        ("replace-empty-needle",
         'print(replace("abc", "", "-")); print(replace("", "", "-")); '
         'print(replace("abc", "", "")); print(replace("ab", "", "xy")); '
         # and the ordinary needle must still behave
         'print(replace("abc", "b", "-")); print(replace("abc", "z", "-"));',
         "-a-b-c-\n-\nabc\nxyaxybxy\na-c\nabc"),
        # The C VM never compiled with the SHA-512 family in it, so nothing had
        # compared these. The values are Python's hashlib's.
        ("crypto", 'print(sha512("abc")); print(sha512(repeat("a", 112))); '
                   'print(pbkdf2_sha256("password", "salt", 2, 32)); '
                   'print(base64url_decode(base64url_encode("Ação!?"))); '
                   'try { print(base64url_decode("**")); } catch (string e) { print("E"); } '
                   'print(len(random_token(8)));',
         _hashlib.sha512(b"abc").hexdigest() + "\n"
         + _hashlib.sha512(b"a" * 112).hexdigest() + "\n"
         + _hashlib.pbkdf2_hmac("sha256", b"password", b"salt", 2, 32).hex() + "\n"
         + "Ação!?\nE\n16"),
        ("stdlib2", 'print(pad_start("7", 3, "0")); print(pad_start("x", 5, "ab")); '
                    'print(pad_end("x", 5, "ab")); print(pad_start("toolong", 3, " ")); '
                    'int[] a = [1, 2, 3]; int[] b = [4, 5]; int[] c = concat(a, b); '
                    'print(len(c) + index_of(c, 5)); '
                    'int[] d = [2, 2, 3, 2]; print(count(d, 2)); print(count(d, 9)); '
                    'print(sum(d)); number[] f = [1.5, 2.5, 1.0]; print(sum(f)); '
                    'int[] e = []; print(sum(e));'),
        ("collections", 'int[] a = [3, 1, 4, 1, 5, 9, 2, 6]; '
                        'int[] s = sort(a); string o = ""; '
                        'for (int i in 0..len(s)) { o = o + to_string(s[i]) + " "; } print(o); '
                        'int[] r = reverse(a); o = ""; '
                        'for (int i in 0..len(r)) { o = o + to_string(r[i]) + " "; } print(o); '
                        'int[] sl = slice(a, 2, 5); o = ""; '
                        'for (int i in 0..len(sl)) { o = o + to_string(sl[i]) + " "; } print(o); '
                        'print(index_of(a, 5)); print(index_of(a, 7)); '
                        'string[] w = ["pear", "apple", "fig"]; string[] sw = sort(w); '
                        'print(join(sw, ",")); '
                        'number[] f = [2.5, 1.5, 3.0]; number[] sf = sort(f); '
                        'print(to_string(sf[0]) + " " + to_string(sf[2]));'),
    ]
    # entries are (name, src) or (name, src, expected_output). The optional
    # third element is an ABSOLUTE correctness check: Go == C only proves the
    # two engines agree, and a bug present in both would pass silently (that is
    # exactly how the f(a)(b) mis-parse of 10.10 slipped through).
    for entry in sem:
        name, src = entry[0], entry[1]
        expected = entry[2] if len(entry) > 2 else None
        with tempfile.NamedTemporaryFile(suffix=".cryo", delete=False, mode="w", encoding="utf-8") as tc:
            tc.write(src); sc = tc.name
        with tempfile.NamedTemporaryFile(suffix=".pyro", delete=False) as tp:
            sp_ = tp.name
        rc, _o, _e = run_command([sys.executable, CRYOC, sc, "--backend", "pyro",
                                  "-o", sp_, "--no-banner"])
        if rc != 0:
            print(f"[FAIL] {name}: did not compile to pyro"); failed += 1
        else:
            g_, go_o, _ = run_command([GO_VM, sp_])
            c_, c_o, _ = run_command([C_VM, sp_])
            go_o, c_o = go_o.replace("\r\n", "\n").strip(), c_o.replace("\r\n", "\n").strip()
            if g_ != c_ or go_o != c_o:
                print(f"[FAIL] {name} diverged")
                print(f"  Go={go_o!r}\n  C ={c_o!r}")
                failed += 1
            elif expected is not None and go_o != expected.strip():
                print(f"[FAIL] {name}: Go == C but the VALUE is wrong")
                print(f"  got     ={go_o!r}\n  expected={expected.strip()!r}")
                failed += 1
            else:
                suffix = " (value verified)" if expected is not None else ""
                print(f"[OK] {name}: Go == C{suffix}")
                passed += 1
        for p in (sc, sp_):
            try: os.remove(p)
            except OSError: pass

    # ── args() / read_file() parity ───────────────────────
    print("\n-- args/read_file parity --")
    rf_target = os.path.join(_root, "Cryo", "examples", "fullstack", "client.cryo").replace("\\", "/")
    nat_src = ('string[] a = args(); print("argc=" + to_string(len(a))); '
               'for (int i = 0; i < len(a); i++) { print(a[i]); } '
               'print("len=" + to_string(len(read_file("' + rf_target + '")))); '
               'print("missing=[" + read_file("no/such/file.txt") + "]");')
    with tempfile.NamedTemporaryFile(suffix=".cryo", delete=False, mode="w", encoding="utf-8") as tc:
        tc.write(nat_src); nat_cryo = tc.name
    with tempfile.NamedTemporaryFile(suffix=".pyro", delete=False) as tp:
        nat_pyro = tp.name
    rc, _o, _e = run_command([sys.executable, CRYOC, nat_cryo, "--backend", "pyro",
                              "-o", nat_pyro, "--no-banner"])
    if rc != 0:
        print("[FAIL] args/read_file: did not compile to pyro"); failed += 1
    else:
        gc_, go_o, _ = run_command([GO_VM, nat_pyro, "alpha", "beta"])
        cc_, c_o, _ = run_command([C_VM, nat_pyro, "alpha", "beta"])
        go_o, c_o = go_o.replace("\r\n", "\n").strip(), c_o.replace("\r\n", "\n").strip()
        # must agree with each other AND actually see the args / read the file
        want = "argc=2\nalpha\nbeta"
        if gc_ == cc_ and go_o == c_o and go_o.startswith(want) and "missing=[]" in go_o:
            print(f"[OK] args/read_file identical (Go == C)")
            passed += 1
        else:
            print("[FAIL] args/read_file diverged")
            print(f"  exit Go={gc_} C={cc_}")
            print(f"  stdout Go={go_o!r}\n         C={c_o!r}")
            failed += 1
    for p in (nat_cryo, nat_pyro):
        try: os.remove(p)
        except OSError: pass

    # ── http_serve() parity ───────────────────────────────
    # Both VMs serve the same directory on their own port; every response
    # (status, content-type, body) must be identical.
    print("\n-- http_serve parity --")
    import socket, time, urllib.request, urllib.error
    serve_dir = os.path.join(_root, "Cryo", "examples", "fullstack", "public")
    srv_src = ('string[] a = args(); http_serve(to_int(a[1]), a[0]);')
    with tempfile.NamedTemporaryFile(suffix=".cryo", delete=False, mode="w", encoding="utf-8") as tc:
        tc.write(srv_src); srv_cryo = tc.name
    with tempfile.NamedTemporaryFile(suffix=".pyro", delete=False) as tp:
        srv_pyro = tp.name
    rc, _o, _e = run_command([sys.executable, CRYOC, srv_cryo, "--backend", "pyro",
                              "-o", srv_pyro, "--no-banner"])
    if rc != 0 or not os.path.isdir(serve_dir):
        print("[SKIP] http_serve: no compiled server or demo dir absent")
    else:
        def _free_port():
            s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
        def _probe(vm):
            port = _free_port()
            proc = subprocess.Popen([vm, srv_pyro, serve_dir, str(port)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            base = f"http://127.0.0.1:{port}"
            res = {}
            try:
                for _ in range(60):
                    try:
                        urllib.request.urlopen(base + "/", timeout=1).read(); break
                    except urllib.error.HTTPError:
                        break
                    except Exception:
                        time.sleep(0.1)
                for name, path in (("index", "/"), ("wasm", "/app.wasm"),
                                   ("missing", "/nope.txt")):
                    try:
                        r = urllib.request.urlopen(base + path, timeout=2)
                        res[name] = (r.status, r.headers.get("Content-Type", ""), r.read())
                    except urllib.error.HTTPError as e:
                        res[name] = (e.code, "", b"")
                    except Exception as e:
                        res[name] = ("ERR", str(e), b"")
            finally:
                proc.terminate()
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired: proc.kill()
            return res
        gres, cres = _probe(GO_VM), _probe(C_VM)
        for name in ("index", "wasm", "missing"):
            g, c = gres.get(name), cres.get(name)
            if g == c and g is not None and g[0] in (200, 404):
                print(f"[OK] http_serve {name}: Go == C (status={g[0]}, type={g[1] or 'n/a'})")
                passed += 1
            else:
                print(f"[FAIL] http_serve {name} diverged")
                print(f"  Go={None if g is None else (g[0], g[1], len(g[2]))}")
                print(f"  C ={None if c is None else (c[0], c[1], len(c[2]))}")
                failed += 1
    for p in (srv_cryo, srv_pyro):
        try: os.remove(p)
        except OSError: pass


    # ── conversions that are OUT OF RANGE ────────────────────
    #
    # This loop above compares the two VMs over the EXAMPLES, and no example
    # converts an out-of-range string — which is why strtoll/strtod
    # saturating here went unnoticed. to_int("99999999999999999999")
    # returned 9223372036854775807 on the C VM and aborted on the Go VM: not
    # a crash and not a refusal, a twenty-digit typo coming back as the
    # largest representable quantity.
    #
    # Written as explicit programs rather than a new example, because what
    # has to be pinned is the DISAGREEMENT, and an example would also have to
    # be something worth shipping as documentation.
    #
    # The underflow and "Inf" cases are here to keep the fix honest in the
    # other direction: strtod sets ERANGE for underflow too, and refusing
    # that would break an agreement the two VMs already had.
    print("\nTesting out-of-range conversions (Go VM vs C VM)...")
    _conv_cases = [
        ('to_int("99999999999999999999")',  "overflow aborts"),
        ('to_int("-99999999999999999999")', "negative overflow aborts"),
        ('to_number("1e999")',              "float overflow aborts"),
        ('to_number("1e-999")',             "underflow is 0, not an error"),
        ('to_number("Inf")',                'literal "Inf" still parses'),
        ('to_int("9223372036854775807")',   "the exact int64 limit parses"),
        ('to_int("42")',                    "an ordinary integer parses"),
    ]
    for _expr, _label in _conv_cases:
        _p = os.path.join(CRYO_EXAMPLES, "_conv_tmp.cryo")
        _out = os.path.join(_root, "build", "_conv_tmp.pyro")
        with open(_p, "w", encoding="utf-8") as _f:
            _f.write("print(%s);\n" % _expr)
        _cc, _co, _ce = run_command([sys.executable, CRYOC, _p, "--backend",
                                     "pyro", "-o", _out, "--no-banner"])
        try:
            os.remove(_p)
        except OSError:
            pass
        if _cc != 0:
            print(f"[FAIL] {_label}: did not compile")
            failed += 1
            continue
        _gc, _go, _ge = run_command([GO_VM, _out])
        _cvc, _cvo, _cve = run_command([C_VM_BIN, _out])
        try:
            os.remove(_out)
        except OSError:
            pass
        _gn = (_go + _ge).replace("\r\n", "\n").strip()
        _cn = (_cvo + _cve).replace("\r\n", "\n").strip()
        # The Go VM prefixes its abort with "[Pyro VM] " and the C VM does
        # not, so compare the Cryo message from the marker onwards — the
        # envelope is each engine's own, the message is the contract (12.13).
        if "[Cryo Security]" in _gn and "[Cryo Security]" in _cn:
            _gn = _gn[_gn.index("[Cryo Security]"):].splitlines()[0]
            _cn = _cn[_cn.index("[Cryo Security]"):].splitlines()[0]
        if _gc == _cvc and _gn == _cn:
            print(f"[OK] {_label}: Go == C (exit={_gc})")
            passed += 1
        else:
            print(f"[FAIL] {_label}: diverged")
            print(f"  Go exit={_gc} {_gn[:90]!r}")
            print(f"  C  exit={_cvc} {_cn[:90]!r}")
            failed += 1

    print(f"\nSummary: {passed} passed, {failed} failed, {skipped} skipped.")
    if failed > 0:
        sys.exit(1)
    else:
        sys.exit(0)

if __name__ == "__main__":
    test_parity()
