"""Builds the Pyro (Go) VM, for the host or for a cross target.

SQLite and PKCS#12 are Go modules, fetched on the first build. Without network
the VM is still worth having, so the build is repeated without them; db_open
and pfx_info then say what is missing.
"""
import os
import subprocess
import sys

# file of pyro/vm that links a module from outside the standard library
_LINKS = ('ext_sqlite.go', 'ext_pkcs12.go')
_OFFLINE = ('missing go.sum entry', 'cannot find module', 'dial tcp',
            'no required module', 'module lookup disabled', 'proxy.golang.org',
            'no such host', 'i/o timeout')


def build(go, srcs, out, vm_dir, extra=(), env=None):
    """`go build` of `srcs`. Returns the CompletedProcess."""
    def run(names):
        # The .go files by name, not '.': pyro/vm also holds the C VM, and
        # `go build .` refuses with "C source files not allowed".
        return subprocess.run([go, 'build', *extra, '-o', out, *names],
                              cwd=vm_dir, env=env, capture_output=True,
                              text=True, encoding='utf-8', errors='replace')

    names = [os.path.basename(s) for s in srcs]
    r = run(names)
    if r.returncode != 0 and any(m in (r.stderr or '') for m in _OFFLINE):
        slim = run([n for n in names if n not in _LINKS])
        if slim.returncode == 0:
            print("⚠  Go modules could not be downloaded: Pyro VM built "
                  "without SQLite and PKCS#12 (db_open, pfx_*)", file=sys.stderr)
            return slim
    return r
