#!/usr/bin/env python3
"""Cryo project scaffolding (`cryoc new`) — Phase 16 / A3.

Templates:
  - lib         reusable Cryo library with pub API + test fn suite
  - cli         command-line application reading args() + test fn suite
  - web         full-stack app (http_serve server + WASM client page) + tests
  - plugin-emp  EMP ERP plugin contract (manifest, domain rules, JSON event)
"""
import argparse
import os
import re
import sys

TEMPLATES = ('lib', 'cli', 'web', 'plugin-emp')


def _safe_ident(name: str) -> str:
    s = re.sub(r'[^a-zA-Z0-9_]', '_', name.strip())
    if not s or s[0].isdigit():
        s = 'app_' + s
    return s


def _files_for(name: str, template: str) -> dict:
    ident = _safe_ident(name)
    toml = (
        '[package]\n'
        f'name = "{name}"\n'
        'version = "0.1.0"\n'
        '\n'
        '[dependencies]\n'
    )

    if template == 'lib':
        return {
            'cryo.toml': toml,
            'src/lib.cryo': (
                f'/// Public library API for {name}.\n'
                'pub fn add(int a, int b) -> int ={\n'
                '    return a + b;\n'
                '}\n'
                '\n'
                f'/// Formats a greeting message from {name}.\n'
                'pub fn greet(string who) -> string ={\n'
                '    return "Hello, " + who + "!";\n'
                '}\n'
            ),
            'tests/lib_test.cryo': (
                'import "../src/lib.cryo" as lib;\n'
                '\n'
                'test fn add_works() ={\n'
                '    assert(lib::add(2, 3) == 5, "2 + 3 should be 5");\n'
                '}\n'
                '\n'
                'test fn greet_works() ={\n'
                '    assert(lib::greet("Cryo") == "Hello, Cryo!", "greeting mismatch");\n'
                '}\n'
            ),
            'README.md': (
                f'# {name}\n\n'
                'Cryo library project created with `cryoc new --template lib`.\n\n'
                '## Commands\n\n'
                '```bash\n'
                'cryoc test tests/lib_test.cryo\n'
                'cryoc doc src/lib.cryo -o docs/\n'
                '```\n'
            ),
        }

    if template == 'cli':
        return {
            'cryo.toml': toml,
            'src/app.cryo': (
                '/// Builds the CLI greeting line.\n'
                'pub fn format_banner(string target) -> string ={\n'
                f'    return "[{name}] hello, " + target;\n'
                '}\n'
            ),
            'src/main.cryo': (
                'import "./app.cryo" as app;\n'
                '\n'
                'string[] argv = args();\n'
                'string target = "world";\n'
                'if (len(argv) > 0) {\n'
                '    target = argv[0];\n'
                '}\n'
                'print(app::format_banner(target));\n'
            ),
            'tests/cli_test.cryo': (
                'import "../src/app.cryo" as app;\n'
                '\n'
                'test fn banner_formats_name() ={\n'
                f'    assert(app::format_banner("Cryo") == "[{name}] hello, Cryo", "banner mismatch");\n'
                '}\n'
            ),
            'README.md': (
                f'# {name}\n\n'
                'Cryo CLI application created with `cryoc new --template cli`.\n\n'
                '## Commands\n\n'
                '```bash\n'
                'cryoc test tests/cli_test.cryo\n'
                'cryoc src/main.cryo --backend pyro --run\n'
                'cryoc src/main.cryo --backend go --run\n'
                'cryoc src/main.cryo --backend node --run\n'
                '```\n'
            ),
        }

    if template == 'web':
        return {
            'cryo.toml': toml,
            'src/client.cryo': (
                f'/// Client-side WASM numeric functions for {name}.\n'
                'pub fn square(int n) -> int ={\n'
                '    return n * n;\n'
                '}\n'
                '\n'
                '/// Computes the n-th Fibonacci number.\n'
                'pub fn fib(int n) -> int ={\n'
                '    if (n < 2) { return n; }\n'
                '    return fib(n - 1) + fib(n - 2);\n'
                '}\n'
            ),
            'src/server.cryo': (
                f'// Full-stack Pyro HTTP server for {name}\n'
                'string[] argv = args();\n'
                'string dir = "public";\n'
                'int port = 8080;\n'
                'if (len(argv) > 0) { dir = argv[0]; }\n'
                'if (len(argv) > 1) { port = to_int(argv[1]); }\n'
                'http_serve(port, dir);\n'
            ),
            'public/index.html': (
                '<!doctype html>\n'
                '<html lang="en">\n'
                '<head>\n'
                '  <meta charset="utf-8">\n'
                f'  <title>{name} — Cryo Web + WASM</title>\n'
                '</head>\n'
                '<body>\n'
                f'  <h1>{name}</h1>\n'
                '  <pre id="out">Loading app.wasm...</pre>\n'
                '  <script>\n'
                '    WebAssembly.instantiateStreaming(fetch("app.wasm"), {\n'
                '      env: { log: (x) => console.log(x) }\n'
                '    }).then(({ instance }) => {\n'
                '      const r = instance.exports.fib(10n);\n'
                '      document.getElementById("out").textContent = "fib(10) = " + r;\n'
                '    });\n'
                '  </script>\n'
                '</body>\n'
                '</html>\n'
            ),
            'tests/web_test.cryo': (
                'import "../src/client.cryo" as client;\n'
                '\n'
                'test fn wasm_client_math() ={\n'
                '    assert(client::square(6) == 36, "square(6) must be 36");\n'
                '    assert(client::fib(10) == 55, "fib(10) must be 55");\n'
                '}\n'
            ),
            'README.md': (
                f'# {name}\n\n'
                'Full-stack Cryo web project (`http_serve` + WebAssembly) created with `cryoc new --template web`.\n\n'
                '## Commands\n\n'
                '```bash\n'
                'cryoc test tests/web_test.cryo\n'
                'cryoc src/client.cryo --backend wasm -o public/app.wasm\n'
                'cryoc src/server.cryo --backend pyro --run\n'
                '```\n'
            ),
        }

    if template == 'plugin-emp':
        return {
            'cryo.toml': toml,
            'src/plugin.cryo': (
                f'/// EMP plugin metadata for {name}.\n'
                'pub struct PluginMeta {\n'
                '    string id;\n'
                '    string version;\n'
                '}\n'
                '\n'
                '/// Returns the EMP plugin manifest as JSON.\n'
                'pub fn manifest() -> string ={\n'
                f'    PluginMeta m = PluginMeta {{ id: "{ident}", version: "0.1.0" }};\n'
                '    return json_encode(m);\n'
                '}\n'
                '\n'
                '/// Applies a percentage discount in integer centavos.\n'
                'pub fn apply_discount_cents(int cents, int pct) -> int ={\n'
                '    if (pct <= 0) { return cents; }\n'
                '    if (pct >= 100) { return 0; }\n'
                '    int cut = (cents * pct) / 100;\n'
                '    return cents - cut;\n'
                '}\n'
            ),
            'tests/plugin_test.cryo': (
                'import "../src/plugin.cryo" as plugin;\n'
                '\n'
                'test fn manifest_is_json() ={\n'
                '    string m = plugin::manifest();\n'
                f'    assert(contains(m, "{ident}"), "manifest must contain plugin id");\n'
                '}\n'
                '\n'
                'test fn discount_cents_calculation() ={\n'
                '    assert(plugin::apply_discount_cents(10000, 15) == 8500, "15% off R$100.00 = R$85.00");\n'
                '    assert(plugin::apply_discount_cents(500, 0) == 500, "0% off unchanged");\n'
                '}\n'
            ),
            'README.md': (
                f'# {name} (EMP Plugin)\n\n'
                'EMP ERP plugin project created with `cryoc new --template plugin-emp`.\n\n'
                '## Commands\n\n'
                '```bash\n'
                'cryoc test tests/plugin_test.cryo\n'
                'cryoc src/plugin.cryo --backend pyro --emit-only\n'
                'cryoc src/plugin.cryo --backend go --emit-only\n'
                'cryoc src/plugin.cryo --backend node --emit-only\n'
                '```\n'
            ),
        }

    raise ValueError(f"unknown template '{template}' (expected one of: {', '.join(TEMPLATES)})")


def create_project(name: str, template: str = 'cli', base_dir: str = '.') -> str:
    if not name or '/' in name or '\\' in name or name in ('.', '..'):
        raise ValueError(f"invalid project name: '{name}'")
    if template not in TEMPLATES:
        raise ValueError(f"unknown template '{template}' (choose from {', '.join(TEMPLATES)})")
    target = os.path.abspath(os.path.join(base_dir, name))
    if os.path.exists(target) and os.listdir(target):
        raise FileExistsError(f"target directory already exists and is not empty: {target}")
    files = _files_for(name, template)
    for rel, content in files.items():
        full = os.path.join(target, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8', newline='\n') as f:
            f.write(content)
    return target


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog='cryoc new',
        description='Create a new Cryo project from a template (lib, cli, web, plugin-emp).',
    )
    ap.add_argument('name', help='Project directory name')
    ap.add_argument('-t', '--template', choices=TEMPLATES, default='cli',
                    help='Project template (default: cli)')
    ap.add_argument('--dir', default='.', help='Parent directory (default: current directory)')
    args = ap.parse_args(argv)
    try:
        dest = create_project(args.name, template=args.template, base_dir=args.dir)
    except Exception as e:
        print(f"[cryoc new] error: {e}", file=sys.stderr)
        return 1
    print(f"Created Cryo '{args.template}' project at {dest}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
