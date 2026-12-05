"""Watch which expert layers are in llama-server's working set while it runs.
Run during a prompt to see if a moving 'frontier' is visible.
Usage: python probe_position.py <model.gguf> <pid> [seconds]
"""
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gguf_layout import read_layout, expert_ranges_by_layer
from winmem import RemoteView

path, pid = sys.argv[1], int(sys.argv[2])
secs = float(sys.argv[3]) if len(sys.argv) > 3 else 30
layers = expert_ranges_by_layer(read_layout(path)[0])
SAMPLES = 32
offs, owner = [], []
for L, rs in layers.items():
    total = sum(s for _, s in rs)
    for i in range(SAMPLES):
        pos = total * i // SAMPLES
        for off, size in rs:              # map position inside the layer to a file offset
            if pos < size:
                offs.append(off + pos); owner.append(L); break
            pos -= size
rv = RemoteView(pid, os.path.basename(path))
print('view base', hex(rv.base))
t0 = time.perf_counter()
while time.perf_counter() - t0 < secs:
    res = rv.resident(offs)
    frac = {}
    for L, r in zip(owner, res):
        frac[L] = frac.get(L, 0) + r
    line = ''.join(' ' if frac[L] == 0 else ('#' if frac[L] > SAMPLES * 0.6 else '+') for L in layers)
    print(f'{time.perf_counter()-t0:6.1f}s |{line}|', flush=True)
    time.sleep(0.5)
