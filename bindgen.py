#!/usr/bin/env python3
# ============================================================
#  Burnout — Polyglot Host Bindings Generator (`cryoc bindgen`)
#
#  Generates typed wrapper bindings for Python, Node.js, Go,
#  and C so host programs in those languages can call `pub fn`
#  functions compiled inside a `.pyro` binary via `cryoc_native`.
#
#  Usage:
#      cryoc bindgen <lib.cryo> --lang <python|node|go|c> [-o out]
#                    [--pyro path/to/lib.pyro] [--cli path/to/cryoc_native]
# ============================================================
import os
import sys
from typing import List, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CRYO_DIR = os.path.join(ROOT, 'Cryo')

for _p in (CRYO_DIR, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ast_nodes import FunctionDecl
from lexer import Lexer
from modules import resolve_modules
from parser import Parser


def _extract_exported_fns(cryo_path: str) -> List[FunctionDecl]:
    with open(cryo_path, 'r', encoding='utf-8') as f:
        src = f.read()
    prog = Parser(Lexer(src).tokenize()).parse()
    prog = resolve_modules(prog, base_dir=os.path.dirname(os.path.abspath(cryo_path)))
    pub_fns = [
        n for n in prog.statements
        if isinstance(n, FunctionDecl)
        and getattr(n, 'is_pub', False)
        and not getattr(n, 'is_test', False)
        and not n.name.startswith('__cryo_')
    ]
    if pub_fns:
        return pub_fns
    return [
        n for n in prog.statements
        if isinstance(n, FunctionDecl)
        and n.name != 'main'
        and not getattr(n, 'is_test', False)
        and not n.name.startswith('__cryo_')
    ]


def _default_cli_path() -> str:
    ext = '.exe' if os.name == 'nt' else ''
    return os.path.join(ROOT, 'build', 'cryoc_native' + ext)


def _py_type(ct: str) -> str:
    if not ct or ct == 'void':
        return 'None'
    base = ct.rstrip('?')
    m = {'int': 'int', 'number': 'float', 'string': 'str', 'bool': 'bool'}
    if base in m:
        return m[base]
    if base.endswith('[]'):
        return 'list'
    if base.startswith('map<'):
        return 'dict'
    return 'object'


def _py_conv(ct: str, expr: str) -> str:
    base = (ct or '').rstrip('?')
    if base == 'int':
        return f'int({expr})'
    if base == 'number':
        return f'float({expr})'
    if base == 'bool':
        return f'({expr}.strip().lower() == "true")'
    if base in ('', 'void'):
        return 'None'
    return expr


def _js_type(ct: str) -> str:
    base = (ct or '').rstrip('?')
    if base in ('int', 'number'):
        return 'number'
    if base == 'string':
        return 'string'
    if base == 'bool':
        return 'boolean'
    if base.endswith('[]'):
        return 'Array'
    if base.startswith('map<'):
        return 'Object'
    return 'any'


def _js_conv(ct: str, expr: str) -> str:
    base = (ct or '').rstrip('?')
    if base == 'int':
        return f'Number.parseInt({expr}, 10)'
    if base == 'number':
        return f'Number.parseFloat({expr})'
    if base == 'bool':
        return f'({expr}.trim() === "true")'
    if base in ('', 'void'):
        return 'undefined'
    return expr


def _go_type(ct: str) -> str:
    base = (ct or '').rstrip('?')
    if base == 'int':
        return 'int64'
    if base == 'number':
        return 'float64'
    if base == 'bool':
        return 'bool'
    return 'string'


def _go_export_name(name: str) -> str:
    parts = [p for p in name.split('_') if p]
    return ''.join(p[:1].upper() + p[1:] for p in parts) or 'Fn'


def _c_type(ct: str) -> str:
    base = (ct or '').rstrip('?')
    if base == 'int':
        return 'int64_t'
    if base == 'number':
        return 'double'
    if base == 'bool':
        return 'bool'
    if base in ('', 'void'):
        return 'void'
    return 'const char*'


def gen_python_bindings(fns: List[FunctionDecl], pyro_path: str, cli_path: str, mod_name: str) -> str:
    lines = [
        f'# Auto-generated Python bindings for Cryo module `{mod_name}`',
        '# Calls the compiled .pyro binary via `cryoc_native call` (zero Burnout dependency).',
        'import os',
        'import subprocess',
        '',
        f'DEFAULT_PYRO = {pyro_path!r}',
        f'DEFAULT_CLI  = {cli_path!r}',
        '',
        '',
        'class CryoModule:',
        '    def __init__(self, pyro_path: str = DEFAULT_PYRO, cli_path: str = DEFAULT_CLI):',
        '        self.pyro_path = pyro_path',
        '        self.cli_path = cli_path',
        '',
        '    def _call_raw(self, fn_name: str, *args) -> str:',
        '        cmd = [self.cli_path, "call", self.pyro_path, fn_name] + [',
        '            ("true" if a else "false") if isinstance(a, bool) else str(a)',
        '            for a in args',
        '        ]',
        '        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")',
        '        if r.returncode != 0:',
        '            raise RuntimeError(f"Cryo call `{fn_name}` failed: {r.stderr or r.stdout}")',
        '        out = (r.stdout or "").replace("\\r\\n", "\\n")',
        '        return out[:-1] if out.endswith("\\n") else out',
        '',
    ]
    for fn in fns:
        params = ', '.join(f'{pn}: {_py_type(pt)}' for pt, pn in fn.params)
        pnames = ', '.join(pn for _pt, pn in fn.params)
        ret = _py_type(fn.return_type)
        call = f'self._call_raw({fn.name!r}' + (f', {pnames}' if pnames else '') + ')'
        conv = _py_conv(fn.return_type, call)
        sig = f'    def {fn.name}(self' + (f', {params}' if params else '') + f') -> {ret}:'
        lines.append(sig)
        if ret == 'None':
            lines.append(f'        {call}')
        else:
            lines.append(f'        return {conv}')
        lines.append('')
    lines.append('_default = CryoModule()')
    for fn in fns:
        params = ', '.join(f'{pn}: {_py_type(pt)}' for pt, pn in fn.params)
        pnames = ', '.join(pn for _pt, pn in fn.params)
        ret = _py_type(fn.return_type)
        lines.append(f'def {fn.name}({params}) -> {ret}:')
        lines.append(f'    return _default.{fn.name}({pnames})')
        lines.append('')
    return '\n'.join(lines)


def gen_node_bindings(fns: List[FunctionDecl], pyro_path: str, cli_path: str, mod_name: str) -> str:
    lines = [
        f'// Auto-generated Node.js bindings for Cryo module `{mod_name}`',
        '// Calls the compiled .pyro binary via `cryoc_native call`.',
        "'use strict';",
        'const { execFileSync } = require("child_process");',
        '',
        f'const DEFAULT_PYRO = {pyro_path!r};',
        f'const DEFAULT_CLI  = {cli_path!r};',
        '',
        'class CryoModule {',
        '  constructor(pyroPath = DEFAULT_PYRO, cliPath = DEFAULT_CLI) {',
        '    this.pyroPath = pyroPath;',
        '    this.cliPath = cliPath;',
        '  }',
        '  _callRaw(fnName, args) {',
        '    const argv = ["call", this.pyroPath, fnName, ...args.map(a => String(a))];',
        '    const out = execFileSync(this.cliPath, argv, { encoding: "utf8" }).replace(/\\r\\n/g, "\\n");',
        '    return out.endsWith("\\n") ? out.slice(0, -1) : out;',
        '  }',
    ]
    for fn in fns:
        pnames = ', '.join(pn for _pt, pn in fn.params)
        lines.append('  /**')
        for pt, pn in fn.params:
            lines.append(f'   * @param {{{_js_type(pt)}}} {pn}')
        lines.append(f'   * @returns {{{_js_type(fn.return_type)}}}')
        lines.append('   */')
        lines.append(f'  {fn.name}({pnames}) {{')
        raw = f'this._callRaw({fn.name!r}, [{pnames}])'
        conv = _js_conv(fn.return_type, raw)
        if conv == 'undefined':
            lines.append(f'    {raw};')
        else:
            lines.append(f'    return {conv};')
        lines.append('  }')
    lines.append('}')
    lines.append('')
    lines.append('const _default = new CryoModule();')
    exports = ['CryoModule']
    for fn in fns:
        pnames = ', '.join(pn for _pt, pn in fn.params)
        lines.append(f'function {fn.name}({pnames}) {{ return _default.{fn.name}({pnames}); }}')
        exports.append(fn.name)
    lines.append(f'module.exports = {{ {", ".join(exports)} }};')
    lines.append('')
    return '\n'.join(lines)


def gen_go_bindings(fns: List[FunctionDecl], pyro_path: str, cli_path: str, mod_name: str) -> str:
    pkg = ''.join(ch for ch in mod_name.lower() if ch.isalnum() or ch == '_') or 'cryomod'
    if pkg[0].isdigit():
        pkg = 'm_' + pkg
    # escape Windows paths for Go raw strings
    lines = [
        f'// Auto-generated Go bindings for Cryo module `{mod_name}`',
        f'package {pkg}',
        '',
        'import (',
        '\t"fmt"',
        '\t"os/exec"',
        '\t"strconv"',
        '\t"strings"',
        ')',
        '',
        f'const DefaultPyro = "{pyro_path.replace(chr(92), "/")}"',
        f'const DefaultCLI  = "{cli_path.replace(chr(92), "/")}"',
        '',
        'type CryoModule struct {',
        '\tPyroPath string',
        '\tCLIPath  string',
        '}',
        '',
        'func NewCryoModule() *CryoModule {',
        '\treturn &CryoModule{PyroPath: DefaultPyro, CLIPath: DefaultCLI}',
        '}',
        '',
        'func (m *CryoModule) callRaw(fnName string, args ...any) (string, error) {',
        '\targv := make([]string, 0, 3+len(args))',
        '\targv = append(argv, "call", m.PyroPath, fnName)',
        '\tfor _, a := range args {',
        '\t\targv = append(argv, fmt.Sprint(a))',
        '\t}',
        '\tout, err := exec.Command(m.CLIPath, argv...).CombinedOutput()',
        '\tif err != nil {',
        '\t\treturn "", fmt.Errorf("cryo call %s failed: %v (%s)", fnName, err, string(out))',
        '\t}',
        '\ts := strings.ReplaceAll(string(out), "\\r\\n", "\\n")',
        '\treturn strings.TrimSuffix(s, "\\n"), nil',
        '}',
        '',
    ]
    for fn in fns:
        gname = _go_export_name(fn.name)
        params = ', '.join(f'{pn} {_go_type(pt)}' for pt, pn in fn.params)
        pnames = ', '.join(pn for _pt, pn in fn.params)
        base_ret = (fn.return_type or '').rstrip('?')
        gt = _go_type(fn.return_type)
        call_args = f'"{fn.name}"' + (f', {pnames}' if pnames else '')
        lines.append(f'func (m *CryoModule) {gname}({params}) ({gt}, error) {{')
        lines.append(f'\traw, err := m.callRaw({call_args})')
        if base_ret == 'int':
            lines.append('\tif err != nil { return 0, err }')
            lines.append('\treturn strconv.ParseInt(strings.TrimSpace(raw), 10, 64)')
        elif base_ret == 'number':
            lines.append('\tif err != nil { return 0, err }')
            lines.append('\treturn strconv.ParseFloat(strings.TrimSpace(raw), 64)')
        elif base_ret == 'bool':
            lines.append('\tif err != nil { return false, err }')
            lines.append('\treturn strings.TrimSpace(raw) == "true", nil')
        else:
            lines.append('\tif err != nil { return "", err }')
            lines.append('\treturn raw, nil')
        lines.append('}')
        lines.append('')
    return '\n'.join(lines)


def gen_c_bindings(fns: List[FunctionDecl], pyro_path: str, cli_path: str, mod_name: str) -> str:
    guard = 'CRYO_BIND_' + ''.join(ch.upper() if ch.isalnum() else '_' for ch in mod_name) + '_H'
    lines = [
        f'/* Auto-generated C11 header bindings for Cryo module `{mod_name}` */',
        f'#ifndef {guard}',
        f'#define {guard}',
        '',
        '#include <stdbool.h>',
        '#include <stdint.h>',
        '#include <stdio.h>',
        '#include <stdlib.h>',
        '#include <string.h>',
        '',
        f'#define CRYO_DEFAULT_PYRO "{pyro_path.replace(chr(92), "/")}"',
        f'#define CRYO_DEFAULT_CLI  "{cli_path.replace(chr(92), "/")}"',
        '',
        '/* Invoke any exported function in a .pyro artifact via cryoc_native. */',
        'static inline int cryo_call_raw(const char* cli, const char* pyro, const char* fn, const char* args_joined, char* out_buf, size_t out_cap) {',
        '    char cmd[2048];',
        '    snprintf(cmd, sizeof(cmd), "\\"%s\\" call \\"%s\\" %s %s", cli, pyro, fn, args_joined ? args_joined : "");',
        '#ifdef _WIN32',
        '    FILE* p = _popen(cmd, "r");',
        '#else',
        '    FILE* p = popen(cmd, "r");',
        '#endif',
        '    if (!p) return -1;',
        '    size_t n = fread(out_buf, 1, out_cap - 1, p);',
        '    out_buf[n] = \'\\0\';',
        '#ifdef _WIN32',
        '    return _pclose(p);',
        '#else',
        '    return pclose(p);',
        '#endif',
        '}',
        '',
        '/* Exported Cryo function signatures */',
    ]
    for fn in fns:
        ct = _c_type(fn.return_type)
        cparams = ', '.join(f'{_c_type(pt)} {pn}' for pt, pn in fn.params) or 'void'
        lines.append(f'/* Cryo fn `{fn.name}` */')
        lines.append(f'{ct} cryo_{fn.name}({cparams});')
    lines.append('')
    lines.append(f'#endif /* {guard} */')
    lines.append('')
    return '\n'.join(lines)


def generate_bindings(cryo_path: str, lang: str, out_path: str = None,
                      pyro_path: str = None, cli_path: str = None) -> Tuple[str, str]:
    ll = lang.strip().lower()
    if ll in ('py', 'python'):
        ll, ext = 'python', '_cryo.py'
    elif ll in ('node', 'js', 'javascript'):
        ll, ext = 'node', '_cryo.js'
    elif ll == 'go':
        ll, ext = 'go', '_cryo.go'
    elif ll == 'c':
        ll, ext = 'c', '_cryo.h'
    else:
        raise SystemExit(f"[bindgen] unsupported target language '{lang}' (choose: python, node, go, c)")

    stem = os.path.splitext(os.path.basename(cryo_path))[0]
    if pyro_path is None:
        pyro_path = os.path.splitext(os.path.abspath(cryo_path))[0] + '.pyro'
    if cli_path is None:
        cli_path = _default_cli_path()
    if out_path is None:
        out_path = os.path.join(os.path.dirname(os.path.abspath(cryo_path)), stem + ext)

    fns = _extract_exported_fns(cryo_path)
    if ll == 'python':
        code = gen_python_bindings(fns, pyro_path, cli_path, stem)
    elif ll == 'node':
        code = gen_node_bindings(fns, pyro_path, cli_path, stem)
    elif ll == 'go':
        code = gen_go_bindings(fns, pyro_path, cli_path, stem)
    else:
        code = gen_c_bindings(fns, pyro_path, cli_path, stem)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or '.', exist_ok=True)
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(code)
    return out_path, code


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ('-h', '--help'):
        print("usage: cryoc bindgen <lib.cryo> --lang <python|node|go|c> [-o out] [--pyro path] [--cli path]")
        return 0
    cryo_path = None
    lang = 'python'
    out_path = None
    pyro_path = None
    cli_path = None
    i = 0
    while i < len(argv):
        if argv[i] == '--lang' and i + 1 < len(argv):
            lang = argv[i + 1]; i += 2
        elif argv[i] == '-o' and i + 1 < len(argv):
            out_path = argv[i + 1]; i += 2
        elif argv[i] == '--pyro' and i + 1 < len(argv):
            pyro_path = argv[i + 1]; i += 2
        elif argv[i] == '--cli' and i + 1 < len(argv):
            cli_path = argv[i + 1]; i += 2
        elif not argv[i].startswith('-') and cryo_path is None:
            cryo_path = argv[i]; i += 1
        else:
            print(f"[bindgen] unknown argument: {argv[i]}", file=sys.stderr)
            return 2
    if not cryo_path:
        print("[bindgen] missing <lib.cryo> input file", file=sys.stderr)
        return 2
    out, _ = generate_bindings(cryo_path, lang, out_path=out_path, pyro_path=pyro_path, cli_path=cli_path)
    print(f"[bindgen] generated {lang} bindings -> {out}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
