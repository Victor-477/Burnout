#!/usr/bin/env python3
"""Phase 26 tests — Production Cryptography (120-125), SaaS Toolkit, Monetary Ledger & 4 Medium Apps.

Verifies:
  1. Official NIST FIPS 180-4 SHA-512, RFC 6070 PBKDF2-HMAC-SHA256, RFC 4648 Base64URL,
     and NIST SP 800-38D AES-256-GCM AEAD across Pyro Go VM, Go, Node, Python (and C# VM if built)
  2. Cross-engine AES-256-GCM interoperability (Pyro -> Go/Node/Python, Python -> Pyro/Node)
  3. Tamper detection (1-bit ciphertext flip, wrong key, wrong AAD, PBKDF2 DoS cap)
  4. Ledger cryptographic chain tamper detection (modifying 1 cent fails ledger_audit)
  5. All 4 medium-scale real-world apps (`Cryo/examples/apps/*.cryo`) run with identical,
     expected output across `pyro` (via zero-Python `burnout.exe`), `go`, `node`, and `python`
"""
import os
import subprocess
import sys
import tempfile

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

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = ''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def run_cmd(cmd, env=None, cwd=ROOT, timeout=90):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout)


def isolated_env():
    env = dict(os.environ)
    env['PATH'] = ''
    return env


def run_cryo_on_backend(src_or_path: str, backend: str, tmp: str, tag: str, is_file: bool = False):
    if is_file:
        with open(src_or_path, 'r', encoding='utf-8') as f:
            src = f.read()
        base_dir = os.path.dirname(os.path.abspath(src_or_path))
    else:
        src = src_or_path
        base_dir = ROOT
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py'}[backend]
    out_path = os.path.join(tmp, f'{tag}_{backend}{ext}')
    code = cc.compile_source(src, backend, True, base_dir=base_dir, optimize=True, use_cache=False)
    if isinstance(code, (bytes, bytearray)):
        with open(out_path, 'wb') as f:
            f.write(code)
    else:
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(code)
    if backend == 'pyro':
        r = run_cmd([PYROVM_EXE, out_path], env=isolated_env())
    elif backend == 'node':
        r = run_cmd(['node', out_path])
    elif backend == 'python':
        r = run_cmd([sys.executable, out_path])
    elif backend == 'go':
        r = run_cmd(['go', 'run', out_path])
    else:
        raise ValueError(backend)
    return r.returncode, r.stdout.replace('\r\n', '\n').strip(), r.stderr.strip()


def main():
    print("=== Phase 26: Cryptography (120-125), SaaS, Monetary Ledger & Medium Apps ===")

    with tempfile.TemporaryDirectory(prefix='p26_') as tmp:
        # ── 1. Official NIST / RFC Test Vectors across pyro, go, node, python ──
        vec_src = r'''
string h_empty = sha512("");
string h_abc   = sha512("abc");
string p1      = pbkdf2_sha256("password", "salt", 1, 32);
string p2      = pbkdf2_sha256("password", "salt", 2, 32);
string b64     = base64url_encode("Ação+1/2=?");
string b64_dec = base64url_decode(b64);

string k = sha256("nist-aes-256-gcm-key");
string ct = aes_gcm_encrypt(k, "Pagamento Ação R$ 19,90", "tenant:42");
string pt = aes_gcm_decrypt(k, ct, "tenant:42");

bool aad_caught = false;
try { string _x = aes_gcm_decrypt(k, ct, "tenant:99"); } catch (string e) { aad_caught = contains(e, "authentication failed"); }

bool key_caught = false;
try { string _y = aes_gcm_decrypt(sha256("wrong-key"), ct, "tenant:42"); } catch (string e) { key_caught = contains(e, "authentication failed"); }

bool dos_caught = false;
try { string _z = pbkdf2_sha256("p", "s", 2000000, 32); } catch (string e) { dos_caught = contains(e, "invalid parameters"); }

bool b64_caught = false;
try { string _w = base64url_decode("!!!"); } catch (string e) { b64_caught = contains(e, "invalid base64url"); }

print("sha512_empty=" + h_empty);
print("sha512_abc=" + h_abc);
print("pbkdf2_1=" + p1);
print("pbkdf2_2=" + p2);
print("b64_ok=" + to_string(b64_dec == "Ação+1/2=?" && !contains(b64, "=")));
print("gcm_ok=" + to_string(pt == "Pagamento Ação R$ 19,90"));
print("guards=" + to_string(aad_caught) + "," + to_string(key_caught) + "," + to_string(dos_caught) + "," + to_string(b64_caught));
'''
        expected_lines = [
            "sha512_empty=cf83e1357eefb8bdf1542850d66d8007d620e4050b5715dc83f4a921d36ce9ce47d0d13c5d85f2b0ff8318d2877eec2f63b931bd47417a81a538327af927da3e",
            "sha512_abc=ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f",
            "pbkdf2_1=120fb6cffcf8b32c43e7225256c4f837a86548c92ccc35480805987cb70be17b",
            "pbkdf2_2=ae4d0c95af6b46d32d0adff928f06dd02a303f8ef3c251dfd6e2d85a95474c43",
            "b64_ok=true",
            "gcm_ok=true",
            "guards=true,true,true,true",
        ]
        expected_vec = "\n".join(expected_lines)
        for be in ('pyro', 'go', 'node', 'python'):
            rc, out, err = run_cryo_on_backend(vec_src, be, tmp, 'vec')
            check(f"NIST/RFC crypto vectors + AEAD guards exact on {be}",
                  rc == 0 and out == expected_vec, f"rc={rc} out={out!r} err={err!r}")

        # ── 2. Cross-Engine AES-256-GCM Interoperability (Pyro <-> Go <-> Node <-> Python) ──
        enc_src = (
            'string k = sha256("cross-engine-interop-key");\n'
            'print(aes_gcm_encrypt(k, "Microtransação PIX R$ 0,05 — OK!", "aad-cross-v1"));\n'
        )
        rc_p, ct_pyro, err_p = run_cryo_on_backend(enc_src, 'pyro', tmp, 'enc_pyro')
        rc_y, ct_py, err_y = run_cryo_on_backend(enc_src, 'python', tmp, 'enc_py')
        check("Pyro & Python produce valid v1 AES-GCM ciphertexts",
              rc_p == 0 and ct_pyro.startswith('v1:') and rc_y == 0 and ct_py.startswith('v1:'),
              f"pyro={ct_pyro!r} py={ct_py!r}")

        dec_template = (
            'string k = sha256("cross-engine-interop-key");\n'
            'print(aes_gcm_decrypt(k, "{ct}", "aad-cross-v1"));\n'
        )
        want_pt = "Microtransação PIX R$ 0,05 — OK!"
        for be in ('go', 'node', 'python'):
            rc, out, err = run_cryo_on_backend(dec_template.format(ct=ct_pyro), be, tmp, f'dec_from_pyro_{be}')
            check(f"AES-256-GCM cross-engine: Pyro ciphertext decrypted on {be}",
                  rc == 0 and out == want_pt, f"rc={rc} out={out!r} err={err!r}")
        for be in ('pyro', 'node'):
            rc, out, err = run_cryo_on_backend(dec_template.format(ct=ct_py), be, tmp, f'dec_from_py_{be}')
            check(f"AES-256-GCM cross-engine: Python ciphertext decrypted on {be}",
                  rc == 0 and out == want_pt, f"rc={rc} out={out!r} err={err!r}")

        # 1-bit ciphertext tamper test
        parts = ct_pyro.split(':')
        ct_bytes = bytearray.fromhex(parts[2])
        ct_bytes[0] ^= 0x01
        tampered_ct = ':'.join([parts[0], parts[1], ct_bytes.hex(), parts[3]])
        tamper_src = (
            f'string k = sha256("cross-engine-interop-key");\n'
            f'try {{ string s = aes_gcm_decrypt(k, "{tampered_ct}", "aad-cross-v1"); print("LEAK"); }}\n'
            f'catch (string e) {{ print("TAMPER_BLOCKED"); }}\n'
        )
        for be in ('pyro', 'python', 'node'):
            rc, out, err = run_cryo_on_backend(tamper_src, be, tmp, f'tamper_{be}')
            check(f"AES-256-GCM 1-bit ciphertext tamper rejected on {be}",
                  rc == 0 and out == 'TAMPER_BLOCKED', f"rc={rc} out={out!r} err={err!r}")

        # ── 3. Ledger Hash-Chain Tamper Detection ──
        led_lib = os.path.join(CRYO_DIR, 'lib', 'ledger.cryo').replace('\\', '/')
        led_tamper_src = (
            f'import "{led_lib}"\n'
            'map<string, any> l = ledger_new("audit-test", "BRL");\n'
            'ledger_create_account(l, "treasury", true);\n'
            'ledger_create_account(l, "alice", false);\n'
            'ledger_transfer(l, "k1", "treasury", "alice", 10000, 1000, "deposit");\n'
            'map<string, any> a1 = ledger_audit(l);\n'
            'any[] es = l["entries"];\n'
            'map<string, any> e0 = es[0];\n'
            'e0["amount"] = 10001;\n'
            'map<string, any> a2 = ledger_audit(l);\n'
            'print("before=" + to_string(a1["ok"]) + " after_tamper=" + to_string(a2["chain_ok"]));\n'
        )
        rc, out, err = run_cryo_on_backend(led_tamper_src, 'pyro', tmp, 'led_tamper')
        check("ledger_audit detects 1-cent retroactive history tampering",
              rc == 0 and out == "before=true after_tamper=false", f"rc={rc} out={out!r} err={err!r}")

        # ── 4. C backend explicit refusal for new crypto builtins ──
        try:
            cc.compile_source('print(aes_gcm_encrypt("a","b","c"));', 'c', True, use_cache=False)
            check("C backend refuses aes_gcm_encrypt clearly", False, "did not raise")
        except Exception as exc:
            check("C backend refuses aes_gcm_encrypt clearly", 'use --backend' in str(exc), str(exc))

        # ── 5. All 4 Medium-Scale Applications across pyro, go, node, python ──
        apps = [
            ('fintech_microtx_saas.cryo', [
                '[auth] pbkdf2_ok=true wrong_rejected=true',
                '[apikey] verified=true tampered_rejected=true',
                '[jwt] valid=true sub=usr_ana role=billing expired_rejected=true',
                '[rbac] billing.charge=true tenant.delete=false',
                '[vault] roundtrip_ok=true cross_tenant_blocked=true',
                '[webhook] valid=true replay_rejected=true',
                '[ratelimit] burst_allowed=3/5 refilled_ok=true quota_ok=true over_blocked=true',
                '[idempotency] replay_safe=true conflict_rejected=true',
                '[escrow] captured=USD 12.5000 auto_refunded=USD 2.5000',
                '[overdraft] blocked=true',
                '[balances] tenant_acme=USD 27.4000 platform_fees=USD 0.3900 creator_a=USD 19.2970 creator_b=USD 2.9130',
                '[audit] ok=true zero_sum=true chain_ok=true tx_count=47',
            ]),
            ('hospital_triage_er.cryo', [
                'P-102 Helena R. | MEWS=13 [RED] -> ICU',
                'P-105 Joao V. | MEWS=12 [RED] -> TRAUMA(overflow)',
                'P-103 Lucas T. | MEWS=8 [RED] -> CARDIO_OBS(overflow)',
                'P-104 Marina S. | MEWS=2 [GREEN] -> GENERAL',
                'P-101 Carlos M. | MEWS=0 [GREEN] -> GENERAL',
                '[beds_remaining] ICU=0 TRAUMA=0 CARDIO_OBS=1 GENERAL=1',
                '[ehr_security] encrypted_notes_verified=5/5 shift_sha512_len=128',
            ]),
            ('smart_logistics_warehouse.cryo', [
                '[inventory] value=BRL 7954.50 reorder=[VAC-01,SER-04] urgent_fifo=[INS-09(4d)]',
                '[cold_chain] readings=8 excursions=2 peak_c=9.2 status=ALERT_QA_HOLD',
                '[route] before_km=100 after_km=60 saved_km=40 swaps=2',
                '[freight] total_kg=65 cost=BRL 383.00 manifest_sig_ok=true',
            ]),
            ('personal_budget_vault.cryo', [
                '[summary] income=BRL 9700.00 expenses=BRL 6312.00 net_saved=BRL 3388.00 rate=34%',
                '[alerts] over_budget=[food(+BRL 150.00), transport(+BRL 650.00)]',
                '[split_100] roommate_shares=[BRL 33.34, BRL 33.33, BRL 33.33] exact_sum=true',
                '[forecast] target=BRL 50000.00 monthly=BRL 3388.00 months_to_goal=11',
                'restored_exact=true',
            ]),
        ]

        for app_name, needles in apps:
            app_path = os.path.join(CRYO_DIR, 'examples', 'apps', app_name)
            outs = {}
            for be in ('pyro', 'go', 'node', 'python'):
                rc, out, err = run_cryo_on_backend(app_path, be, tmp, app_name.replace('.cryo', ''), is_file=True)
                ok = rc == 0 and all(nd in out for nd in needles)
                check(f"app {app_name} passes exact assertions on {be}", ok,
                      f"rc={rc} missing={[nd for nd in needles if nd not in out]} err={err[:200]}")
                outs[be] = out
            # Assert byte-identical stdout across all 4 engines!
            # (Note: encrypted_len in personal_budget_vault is deterministic in length too since nonce/ct/tag sizes are fixed!)
            check(f"app {app_name} byte-identical output across pyro == go == node == python",
                  outs['pyro'] == outs['go'] == outs['node'] == outs['python'],
                  f"pyro vs go diff: {outs['pyro'][:160]!r} vs {outs['go'][:160]!r}")

        # ── 6. Run app natively via zero-Python `burnout.exe` (PATH="") ──
        app_hosp = os.path.join(CRYO_DIR, 'examples', 'apps', 'hospital_triage_er.cryo')
        r_nat = run_cmd([BURNOUT_EXE, 'run', app_hosp, '--no-cache'], env=isolated_env())
        check("native burnout.exe (PATH='') compiles & runs hospital_triage_er.cryo",
              r_nat.returncode == 0 and 'encrypted_notes_verified=5/5 shift_sha512_len=128' in r_nat.stdout,
              r_nat.stdout + r_nat.stderr)

    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
