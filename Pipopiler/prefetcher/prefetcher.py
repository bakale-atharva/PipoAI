"""Pipopiler expert prefetcher.

llama-server streams MoE expert weights from the SSD through its mmap of the GGUF.
During prompt processing it walks layers 0..N-1 in order, and every batch touches
all experts of a layer. llama.cpp reads a layer, then computes, then reads the next,
so the SSD idles while the GPU/CPU works. This process overlaps the two:

  1. It watches which expert layer's pages are in llama-server's working set
     (QueryWorkingSetEx) to find the layer currently being processed: the "frontier".
  2. When the frontier reaches layer L, it asks Windows to read layers L+1..L+DEPTH
     into RAM with PrefetchVirtualMemory on its own read-only view of the same file.
     The OS shares those physical pages with llama-server, so the next layer's
     faults become cheap soft faults.

During token generation only a few experts per layer are touched, so no frontier
shows up and the prefetcher stays idle (prefetching whole layers there would waste I/O).

Usage: python prefetcher.py --model <gguf> --pid-file <server.pid> [--depth 1] [--log file]
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gguf_layout import read_layout, expert_ranges_by_layer  # noqa: E402
from winmem import FileView, RemoteView  # noqa: E402

SAMPLES = 16          # pages sampled per layer to estimate residency
THRESHOLD = 0.5       # fraction of sampled pages resident => layer is "being processed"


def sample_offsets(layers):
    offs, owner = [], []
    for L, rs in layers.items():
        total = sum(s for _, s in rs)
        for i in range(SAMPLES):
            pos = total * i // SAMPLES + 4096
            for off, size in rs:
                if pos < size:
                    offs.append(off + pos)
                    owner.append(L)
                    break
                pos -= size
    return offs, owner


class Prefetcher:
    def __init__(self, args):
        self.args = args
        self.layers = expert_ranges_by_layer(read_layout(args.model)[0])
        self.order = list(self.layers)
        self.n = len(self.order)
        self.offs, self.owner = sample_offsets(self.layers)
        self.view = FileView(args.model)
        self.remote = None
        self.pid = None
        self.frontier = None
        self.issued = {}          # layer -> time prefetched (this pass)
        self.stats = {'prefetched_layers': 0, 'passes': 0}
        self.log_f = open(args.log, 'a', buffering=1) if args.log else None

    def log(self, msg):
        line = f'{time.strftime("%Y-%m-%d %H:%M:%S")}  {msg}'
        print(line, flush=True)
        if self.log_f:
            self.log_f.write(line + '\n')

    def attach(self):
        try:
            pid = int(open(self.args.pid_file).read().strip())
        except (OSError, ValueError):
            return False
        if pid == self.pid and self.remote:
            return True
        try:
            if self.remote:
                self.remote.close()
            self.remote = RemoteView(pid, os.path.basename(self.args.model))
            self.pid = pid
            self.log(f'attached to llama-server pid {pid}, view @ {hex(self.remote.base)}')
            return True
        except (OSError, RuntimeError) as e:
            self.remote, self.pid = None, None
            self.log(f'attach failed: {e}')
            return False

    def residency(self):
        res = self.remote.resident(self.offs)
        frac = dict.fromkeys(self.order, 0)
        for L, r in zip(self.owner, res):
            frac[L] += r
        return {L: c / SAMPLES for L, c in frac.items()}

    def find_frontier(self, frac):
        hot = [L for L in self.order if frac[L] >= THRESHOLD]
        if not hot:
            return None
        if self.frontier is None:
            return max(hot)
        # pick the hot layer that is furthest *forward* from the previous frontier
        # (cyclic), but not absurdly far: a pass moves ~1 layer per poll at most a few.
        idx = {L: i for i, L in enumerate(self.order)}
        prev = idx[self.frontier]
        best, best_d = None, -1
        for L in hot:
            d = (idx[L] - prev) % self.n
            if d <= self.n // 2 and d > best_d:
                best, best_d = L, d
        return best if best is not None else max(hot)

    def step(self):
        frac = self.residency()
        f = self.find_frontier(frac)
        if f is None:
            return
        if self.frontier is not None and f != self.frontier:
            i_new, i_old = self.order.index(f), self.order.index(self.frontier)
            if i_new < i_old:                        # wrapped around: new pass
                self.stats['passes'] += 1
                self.issued.clear()
        self.frontier = f
        i = self.order.index(f)
        batch = []
        for k in range(1, self.args.depth + 1):
            L = self.order[(i + k) % self.n]
            if L not in self.issued:
                self.issued[L] = time.time()
                batch.extend(self.layers[L])
                self.stats['prefetched_layers'] += 1
        if batch:
            t = time.perf_counter()
            self.view.prefetch(batch)
            if self.args.debug:
                self.log(f'frontier {f:2d} -> prefetch {sorted(set(self.order[(i + k) % self.n] for k in range(1, self.args.depth + 1)))} '
                         f'({sum(s for _, s in batch) >> 20} MiB, call {1000 * (time.perf_counter() - t):.0f} ms)')

    def run(self):
        self.log(f'prefetcher start: {self.n} expert layers, depth {self.args.depth}, poll {self.args.poll_ms} ms')
        last_report = time.time()
        while True:
            if not self.attach():
                time.sleep(5)
                continue
            try:
                self.step()
            except OSError as e:                      # server restarted / handle invalid
                self.log(f'lost server ({e}); re-attaching')
                self.remote, self.pid = None, None
                time.sleep(2)
                continue
            if time.time() - last_report > 600:
                self.log(f'stats {self.stats}')
                last_report = time.time()
            time.sleep(self.args.poll_ms / 1000)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--pid-file', required=True)
    ap.add_argument('--depth', type=int, default=1)
    ap.add_argument('--poll-ms', type=int, default=100)
    ap.add_argument('--log', default='')
    ap.add_argument('--debug', action='store_true')
    Prefetcher(ap.parse_args()).run()
