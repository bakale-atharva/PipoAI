"""Experiment: read all expert tensors once, in layer order, at full speed.
Pages land in the OS file cache, where llama-server's mmap faults can pick them up.
Usage: python naive_reader.py <model.gguf> [max_MiB_per_s]
"""
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gguf_layout import read_layout, expert_ranges_by_layer

CHUNK = 8 << 20
path = sys.argv[1]
limit = float(sys.argv[2]) * 2**20 if len(sys.argv) > 2 else 0
layers = expert_ranges_by_layer(read_layout(path)[0])
t0 = time.perf_counter()
done = 0
with open(path, 'rb', buffering=0) as f:
    for L, ranges in layers.items():
        for off, size in ranges:
            f.seek(off)
            left = size
            while left:
                n = len(f.read(min(CHUNK, left)))
                left -= n
                done += n
                if limit:
                    ahead = done / limit - (time.perf_counter() - t0)
                    if ahead > 0:
                        time.sleep(ahead)
        el = time.perf_counter() - t0
        print(f'layer {L:2d} read by {el:6.1f}s  ({done/2**20/el:6.0f} MiB/s)', flush=True)
print(f'total {done/2**30:.2f} GiB in {time.perf_counter()-t0:.1f}s')
