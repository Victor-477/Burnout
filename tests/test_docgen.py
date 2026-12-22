#!/usr/bin/env python3
"""A5 — cryoc doc (Markdown + HTML documentation for pub items, excluding private items)."""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CRYOC = os.path.join(ROOT, 'Burnout', 'cryoc.py')

_passed = _failed = 0


def check(label, cond, detail=''):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ''))


print("[A5] cryoc doc (Markdown & HTML, generics/traits, strict pub privacy)")

with tempfile.TemporaryDirectory() as tmp:
    # 1. Rich module mixing pub & private items, doc comments, generics, traits, impl
    mod_path = os.path.join(tmp, 'billing.cryo')
    with open(mod_path, 'w', encoding='utf-8') as f:
        f.write('''/// Billing library with public API and private internals.

/// Maximum invoice items.
pub const int MAX_ITEMS = 500;
const int SECRET_LIMIT = 9999;

/// Printable contract for invoices.
pub trait Printable {
    fn format_line() -> string;
}

trait InternalAudit {
    fn secret_audit() -> int;
}

/// Generic wrapper for a public value.
pub struct Pair<A, B> {
    A first;
    B second;
}

struct PrivateVault {
    string secret_token;
}

/// Invoice lifecycle states.
pub enum Status {
    Draft,
    Paid(int)
}

enum HiddenState {
    SecretCode
}

/// Computes bounded maximum over any Printable type.
pub fn max_val<T: Printable>(T a, T b) -> T ={
    return a;
}

fn secret_helper(int x) -> int ={
    return x * 2;
}
''')
    out_dir = os.path.join(tmp, 'out_billing')
    r = subprocess.run([sys.executable, CRYOC, 'doc', mod_path, '-o', out_dir],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    check("cryoc doc succeeds on rich module", r.returncode == 0, r.stderr)

    md_file = os.path.join(out_dir, 'billing.md')
    html_file = os.path.join(out_dir, 'billing.html')
    check("generates both Markdown and HTML", os.path.isfile(md_file) and os.path.isfile(html_file))

    md = open(md_file, encoding='utf-8').read()
    html = open(html_file, encoding='utf-8').read()

    # Public items, generics, traits, and doc comments appear
    check("MD includes pub const MAX_ITEMS and its doc comment",
          'MAX_ITEMS' in md and 'Maximum invoice items.' in md)
    check("MD includes pub trait Printable", 'pub trait Printable' in md and 'fn format_line() -> string;' in md)
    check("MD includes generic pub struct Pair<A, B>", 'pub struct Pair<A, B>' in md)
    check("MD includes pub enum Status with Paid(int)", 'Paid(int)' in md)
    check("MD includes generic bounded pub fn max_val<T: Printable>", 'pub fn max_val<T: Printable>' in md)
    check("HTML includes escaped generics and pub items",
          'Pair&lt;A, B&gt;' in html and 'max_val&lt;T: Printable&gt;' in html and 'Printable' in html)

    # STRICT PRIVACY: private items MUST NEVER appear in either MD or HTML
    for priv in ('SECRET_LIMIT', 'InternalAudit', 'secret_audit', 'PrivateVault',
                 'secret_token', 'HiddenState', 'SecretCode', 'secret_helper'):
        check(f"private item `{priv}` never appears in MD or HTML",
              priv not in md and priv not in html)

    # 2. Runs cleanly on Cryo standard library (`Cryo/lib/store.cryo`)
    store_out = os.path.join(tmp, 'out_stdlib')
    r_std = subprocess.run([sys.executable, CRYOC, 'doc', os.path.join(ROOT, 'Cryo', 'lib'), '-o', store_out],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    check("cryoc doc runs cleanly on Cryo/lib standard library", r_std.returncode == 0, r_std.stderr)
    store_md = open(os.path.join(store_out, 'store.md'), encoding='utf-8').read()
    check("store.md documents pub fn open() and excludes private _data/_path",
          'pub fn open(string path) -> bool' in store_md and '_data' not in store_md and '_path' not in store_md)

    # 3. Runs cleanly on Cryo/examples (all top-level example_*.cryo files)
    ex_out = os.path.join(tmp, 'out_examples')
    ex_files = [
        os.path.join(ROOT, 'Cryo', 'examples', fn)
        for fn in sorted(os.listdir(os.path.join(ROOT, 'Cryo', 'examples')))
        if fn.startswith('example_') and fn.endswith('.cryo')
    ]
    r_ex = subprocess.run([sys.executable, CRYOC, 'doc'] + ex_files + ['-o', ex_out],
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    check(f"cryoc doc runs cleanly across all {len(ex_files)} Cryo/examples/example_*.cryo files",
          r_ex.returncode == 0 and os.path.isfile(os.path.join(ex_out, 'index.md'))
          and os.path.isfile(os.path.join(ex_out, 'index.html')),
          r_ex.stderr)

print(f"\n{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
