"""Minimal GGUF reader: tensor names, byte offsets and sizes (no dependencies).

Usage: python gguf_layout.py <model.gguf>      # prints a per-layer summary
"""
import re
import struct
import sys
from dataclasses import dataclass

_SCALAR = {0: '<B', 1: '<b', 2: '<H', 3: '<h', 4: '<I', 5: '<i', 6: '<f', 7: '<?', 10: '<Q', 11: '<q', 12: '<d'}


@dataclass
class Tensor:
    name: str
    offset: int      # absolute file offset
    size: int        # bytes
    layer: int       # -1 for non-layer tensors
    is_expert: bool  # routed-expert weights (the part streamed from SSD)


def _read(f, fmt):
    return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]


def _string(f):
    return f.read(_read(f, '<Q')).decode('utf-8', 'replace')


def _value(f, t):
    if t in _SCALAR:
        return _read(f, _SCALAR[t])
    if t == 8:
        return _string(f)
    if t == 9:
        it, n = _read(f, '<I'), _read(f, '<Q')
        return [_value(f, it) for _ in range(n)]
    raise ValueError(f'unknown GGUF value type {t}')


def read_layout(path):
    """Return (tensors sorted by offset, metadata dict)."""
    with open(path, 'rb') as f:
        if f.read(4) != b'GGUF':
            raise ValueError('not a GGUF file')
        _read(f, '<I')                       # version
        n_tensors, n_kv = _read(f, '<Q'), _read(f, '<Q')
        meta = {}
        for _ in range(n_kv):
            k = _string(f)
            meta[k] = _value(f, _read(f, '<I'))
        infos = []
        for _ in range(n_tensors):
            name = _string(f)
            nd = _read(f, '<I')
            for _ in range(nd):
                _read(f, '<Q')
            _read(f, '<I')                   # ggml type
            infos.append((name, _read(f, '<Q')))
        align = int(meta.get('general.alignment', 32))
        data_start = (f.tell() + align - 1) // align * align
        f.seek(0, 2)
        file_end = f.tell()

    infos.sort(key=lambda x: x[1])
    tensors = []
    for i, (name, rel) in enumerate(infos):
        start = data_start + rel
        end = data_start + infos[i + 1][1] if i + 1 < len(infos) else file_end
        m = re.match(r'blk\.(\d+)\.', name)
        tensors.append(Tensor(name, start, end - start, int(m.group(1)) if m else -1, '_exps' in name))
    return tensors, meta


def expert_ranges_by_layer(tensors):
    """{layer: [(offset, size), ...]} for routed-expert tensors, merged when contiguous."""
    out = {}
    for t in tensors:
        if not t.is_expert:
            continue
        rs = out.setdefault(t.layer, [])
        if rs and rs[-1][0] + rs[-1][1] == t.offset:
            rs[-1] = (rs[-1][0], rs[-1][1] + t.size)
        else:
            rs.append((t.offset, t.size))
    return dict(sorted(out.items()))


if __name__ == '__main__':
    ts, meta = read_layout(sys.argv[1])
    arch = meta.get('general.architecture')
    print('arch', arch, '| layers', meta.get(f'{arch}.block_count'), '| tensors', len(ts))
    exp = sum(t.size for t in ts if t.is_expert)
    print(f'expert bytes {exp/2**30:.2f} GiB of {sum(t.size for t in ts)/2**30:.2f} GiB')
    layers = expert_ranges_by_layer(ts)
    prev_end = -1
    in_order = True
    for L, rs in layers.items():
        if rs[0][0] < prev_end:
            in_order = False
        prev_end = rs[-1][0] + rs[-1][1]
    print('expert tensors stored in layer order:', in_order)
    for L, rs in list(layers.items())[:3] + list(layers.items())[-2:]:
        print(f'  layer {L:2d}: {len(rs)} range(s), {sum(s for _, s in rs)/2**20:.0f} MiB, first @ {rs[0][0]/2**30:.2f} GiB')
