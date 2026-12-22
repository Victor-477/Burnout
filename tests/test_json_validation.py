#!/usr/bin/env python3
"""B5 (L-05) — Runtime schema validation for `json_decode(...) as T` across pyro, go, node, python."""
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


def run_be(tmp, src, be):
    p = os.path.join(tmp, 'jv.cryo')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(src)
    ext = {'pyro': '.pyro', 'go': '.go', 'node': '.js', 'python': '.py'}[be]
    out = os.path.join(tmp, f'jv_{be}{ext}')
    c = subprocess.run([sys.executable, CRYOC, p, '--backend', be, '-o', out,
                        '--emit-only', '--no-banner', '--no-cache'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if c.returncode != 0:
        return ('compile_err', (c.stderr or c.stdout).strip())
    if be == 'pyro':
        r = subprocess.run([VM, out], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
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


print("[B5 / L-05] json_decode(...) as T runtime validation (catchable [Cryo JSON] errors)")

src = r'''
struct Item {
    int id;
    string name;
    number price;
    bool active;
    string? note;
}

struct Order {
    int order_id;
    Item item;
}

// 1. Valid struct JSON (with optional field omitted)
Item ok_item = json_decode("{\"id\": 42, \"name\": \"Parafuso\", \"price\": 12.5, \"active\": true}") as Item;
print(ok_item.id);
print(ok_item.name);
print(ok_item.price);
print(ok_item.active);
print(ok_item.note == null);

// 2. Phase 15 reproducer: wrong type ("nao-e-int" in int field) -> catchable error!
try {
    Item bad1 = json_decode("{\"id\": \"nao-e-int\", \"name\": \"X\", \"price\": 1.0, \"active\": true}") as Item;
    print("SILENT_BAD_INT:" + to_string(bad1.id));
} catch (string e) {
    print("ERR1:" + e);
}

// 3. Missing required field -> catchable error!
try {
    Item bad2 = json_decode("{\"id\": 1, \"price\": 1.0, \"active\": true}") as Item;
    print("SILENT_MISSING:" + bad2.name);
} catch (string e) {
    print("ERR2:" + e);
}

// 4. Float where int is expected -> catchable error!
try {
    Item bad3 = json_decode("{\"id\": 3.5, \"name\": \"X\", \"price\": 1.0, \"active\": true}") as Item;
    print("SILENT_FLOAT:" + to_string(bad3.id));
} catch (string e) {
    print("ERR3:" + e);
}

// 5. Wrong type on optional field -> catchable error!
try {
    Item bad4 = json_decode("{\"id\": 1, \"name\": \"X\", \"price\": 1.0, \"active\": true, \"note\": 999}") as Item;
    print("SILENT_OPT");
} catch (string e) {
    print("ERR4:" + e);
}

// 6. Nested struct validation
try {
    Order bad5 = json_decode("{\"order_id\": 7, \"item\": {\"id\": \"bad\", \"name\": \"Y\", \"price\": 2.0, \"active\": false}}") as Order;
    print("SILENT_NESTED");
} catch (string e) {
    print("ERR5:" + e);
}

// 7. Typed array validation (int[])
int[] good_arr = json_decode("[10, 20, 30]") as int[];
print(good_arr);
try {
    int[] bad_arr = json_decode("[10, \"oops\", 30]") as int[];
    print("SILENT_ARR");
} catch (string e) {
    print("ERR6:" + e);
}
'''

expected = "\n".join([
    "42",
    "Parafuso",
    "12.5",
    "true",
    "true",
    "ERR1:[Cryo JSON] invalid field 'id' for type 'Item': expected int",
    "ERR2:[Cryo JSON] missing required field 'name' for type 'Item'",
    "ERR3:[Cryo JSON] invalid field 'id' for type 'Item': expected int",
    "ERR4:[Cryo JSON] invalid field 'note' for type 'Item': expected string?",
    "ERR5:[Cryo JSON] invalid field 'id' for type 'Item': expected int",
    "[10, 20, 30]",
    "ERR6:[Cryo JSON] invalid value for type 'int'",
])

with tempfile.TemporaryDirectory() as tmp:
    for be in ('pyro', 'go', 'node', 'python'):
        rc, got = run_be(tmp, src, be)
        if rc == 'skip':
            _skipped += 1
            continue
        check(f"B5 json_decode(...) as T validation identical on {be}",
              rc == 0 and got == expected, f"rc={rc}\ngot:\n{got}")

print(f"\n{_passed} passed, {_failed} failed, {_skipped} skipped")
sys.exit(1 if _failed else 0)
