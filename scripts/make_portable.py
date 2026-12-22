#!/usr/bin/env python3
# ============================================================
#  Burnout — Portable Distribution Packager
#
#  Produces a self-contained `burnout-portable/` directory (and
#  optional .zip) containing the stripped native `burnout[.exe]`
#  binary, standard library `lib/*.cryo`, and portable `burnout.json`
#  so a developer can drop it directly inside any project folder
#  without touching system PATH or installing Python/Go/Node.
# ============================================================
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BURNOUT_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(BURNOUT_DIR)

for _p in (os.path.join(ROOT, 'Cryo'), BURNOUT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_native_cli as _builder


def make_portable(out_dir: str, langs: str = "cryo,go,node,python,c,cpp,rust",
                  zip_archive: bool = False) -> str:
    ext = '.exe' if os.name == 'nt' else ''
    burnout_exe = os.path.join(ROOT, 'build', 'burnout' + ext)
    if not os.path.isfile(burnout_exe):
        _builder.build_native_cli()
    out_abs = os.path.abspath(out_dir)
    if os.path.exists(out_abs):
        shutil.rmtree(out_abs)
    r = subprocess.run(
        [burnout_exe, 'portable', out_abs, '--langs', langs],
        cwd=ROOT, capture_output=True, text=True, errors='replace', timeout=60,
    )
    if r.returncode != 0:
        raise SystemExit(f"[make_portable] failed:\n{r.stdout}\n{r.stderr}")
    print(r.stdout.strip())
    if zip_archive:
        archive = shutil.make_archive(out_abs, 'zip', root_dir=os.path.dirname(out_abs),
                                      base_dir=os.path.basename(out_abs))
        print(f"[make_portable] archive ready: {archive}")
    return out_abs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Package a self-contained Burnout portable directory.")
    ap.add_argument('out_dir', nargs='?', default=os.path.join(ROOT, 'build', 'burnout-portable'))
    ap.add_argument('--langs', default='cryo,go,node,python,c,cpp,rust')
    ap.add_argument('--zip', action='store_true', dest='zip_archive')
    ns = ap.parse_args(argv)
    make_portable(ns.out_dir, langs=ns.langs, zip_archive=ns.zip_archive)
    return 0


if __name__ == '__main__':
    sys.exit(main())
