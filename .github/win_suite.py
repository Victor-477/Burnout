"""Runs one shard of the suites and reports through annotations."""
import glob, os, subprocess, sys, time
root, i, n = os.path.abspath(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
T = sorted(glob.glob(os.path.join(root, 'Burnout', 'tests', 'test_*.py')))[i::n]
bad, ok = [], []
for t in T:
    name, a = os.path.basename(t)[:-3], time.time()
    try:
        r = subprocess.run([sys.executable, t], cwd=root, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        rc, out = r.returncode, r.stdout.decode('utf-8', 'replace')
    except subprocess.TimeoutExpired as e:
        rc, out = 'timeout', (e.stdout or b'').decode('utf-8', 'replace')
    sys.stdout.buffer.write(f'##### {name} rc={rc} {time.time()-a:.0f}s\n{out[-6000:]}\n'.encode()); sys.stdout.flush()
    (ok if rc == 0 else bad).append(name)
    if rc != 0:
        L = out.replace('\r', '').split('\n')
        F = [x for x in L if 'FAIL' in x or 'Error' in x][:12]
        msg = '\n'.join(F + ['...'] + L[-14:])[:3000]
        msg = msg.replace('%', '%25').replace('\n', '%0A')
        sys.stdout.buffer.write(f'::error title={name} rc={rc}::{msg}\n'.encode()); sys.stdout.flush()
print(f'::notice title=summary::ok={len(ok)} bad={len(bad)} {" ".join(bad)}')
sys.exit(bool(bad))
