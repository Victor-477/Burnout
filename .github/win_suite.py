"""Runs one shard of the suites and reports through annotations."""
import glob, os, subprocess, sys, time
root, i, n = os.path.abspath(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])

def note(kind, title, msg):
    msg = msg.replace('\r', '').replace('%', '%25').replace('\n', '%0A')
    sys.stdout.buffer.write(f'::{kind} title={title}::{msg}\n'.encode()); sys.stdout.flush()

B, V = os.path.join(root, 'build'), os.path.join(root, 'Pyro', 'vm')
os.makedirs(B, exist_ok=True)
go = sorted(os.path.basename(f) for f in glob.glob(os.path.join(V, '*.go')))
PY = [sys.executable, os.path.join(root, 'Burnout', 'cryoc.py')]
for name, cmd in [
    ('vm', ['go', 'build', '-o', os.path.join(B, 'pyrovm.exe'), *go]),
    ('vm_go', ['go', 'build', '-o', 'pyrovm_go.exe', *go]),
    ('c', ['gcc', '-O2', '-std=c11', '-o', 'pyrovm.exe', 'main.c', 'pyro_runtime.c', '-lm', '-lws2_32']),
    ('rt', ['gcc', '-O2', '-std=c11', '-c', 'pyro_runtime.c', '-o', os.path.join(B, 'rt.o')]),
    ('cpp', ['g++', '-O2', '-std=c++17', '-o', os.path.join(B, 'pyrovm_cpp.exe'), 'main.cpp',
             os.path.join(B, 'rt.o'), '-lws2_32']),
    ('cs', ['dotnet', 'build', 'csharp/PyroVM.csproj', '-c', 'Release', '-o', B]),
    ('phase12', PY + [os.path.join(root, 'Cryo', 'examples', 'test_phase12.cryo'), '--backend', 'pyro',
                      '-o', os.path.join(B, 'test_phase12.pyro')]),
    ('build-self', PY + ['build-self']),
][:3 if len(sys.argv) > 4 else None]:
    r = subprocess.run(cmd, cwd=V, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout.decode('utf-8', 'replace')
    print('setup', name, r.returncode, flush=True)
    if r.returncode:
        note('error', 'setup ' + name, out[-2500:])

T = sorted(glob.glob(os.path.join(root, 'Burnout', 'tests', 'test_*.py')))[i::n]
T = [t for t in T if 'parity' not in t]
T += [t for t in T if 'fuzz' in t] * 3
print(os.listdir(B))
T = [t for t in T if len(sys.argv) < 5 or os.path.basename(t)[:-3] in sys.argv[4:]]
bad, ok = [], []
for t in T:
    name, a = os.path.basename(t)[:-3], time.time()
    try:
        r = subprocess.run([sys.executable, '-u', '-X', 'faulthandler', t], cwd=root, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=3000)
        rc, out = r.returncode, r.stdout.decode('utf-8', 'replace')
    except subprocess.TimeoutExpired as e:
        rc, out = 'timeout', (e.stdout or b'').decode('utf-8', 'replace')
    sys.stdout.buffer.write(f'##### {name} rc={rc} {time.time()-a:.0f}s\n{out[-6000:]}\n'.encode()); sys.stdout.flush()
    (ok if rc == 0 else bad).append(name)
    if rc != 0:
        L = out.replace('\r', '').split('\n')
        K = [j for j, x in enumerate(L) if '[FAIL]' in x]
        F = [y for j in K for y in L[j:j+4]] or [x for x in L if ('FAIL' in x or 'Error' in x or 'DIFF' in x) and not x.startswith('Skipping')][:14]
        msg = '\n'.join([x[:900] + (' ~~ ' + x[-250:] if len(x) > 1150 else '') for x in F] + ['...'] + L[-60:])[:5000]
        note('error', f'{name} rc={rc}', msg)
print(f'::notice title=summary::ok={len(ok)} bad={len(bad)} {" ".join(bad)}')
sys.exit(bool(bad))
