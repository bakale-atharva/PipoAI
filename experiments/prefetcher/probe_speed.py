"""Measure how fast expert layers can be pulled into RAM.
Compares plain page-faulting (what llama-server does) with PrefetchVirtualMemory.
Usage: python probe_speed.py <model.gguf> [layers_per_test]
"""
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gguf_layout import read_layout, expert_ranges_by_layer
from winmem import FileView

path = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 3
layers = expert_ranges_by_layer(read_layout(path)[0])
v = FileView(path)
keys = list(layers)


def run(label, layer_ids, fn):
    t0 = time.perf_counter()
    total = 0
    for L in layer_ids:
        total += fn(layers[L])
    el = time.perf_counter() - t0
    print(f'{label:<28} {total/2**30:5.2f} GiB in {el:5.2f}s = {total/2**20/el:6.0f} MiB/s', flush=True)


def fault(rs):
    for off, size in rs:
        v.touch(off, size)
    return sum(s for _, s in rs)


def prefetch(rs):
    v.prefetch(rs)          # async request ...
    for off, size in rs:    # ... then wait until it is all resident
        v.touch(off, size)
    return sum(s for _, s in rs)


# Use layers far apart so earlier tests don't leave pages cached for later ones.
run('page faults (like llama)', keys[5:5 + n], fault)
run('PrefetchVirtualMemory', keys[20:20 + n], prefetch)
run('page faults again', keys[30:30 + n], fault)
run('PrefetchVirtualMemory again', keys[12:12 + n], prefetch)
v.close()
