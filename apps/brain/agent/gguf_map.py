"""GGUF layout for the model map: every tensor's file offset, size, shape and type, grouped by layer,
with the byte range of each MoE expert. No dependencies. Grown from
experiments/01-prefetcher/gguf_layout.py, which reads offsets only.

A routed-expert tensor (blk.N.ffn_{gate,up,down}_exps.weight) has shape [ne0, ne1, n_expert], and
the expert index is the slowest dimension, so expert e is one contiguous run of size // n_expert
bytes starting at offset + e * (size // n_expert). The tensor's size here is the gap to the next
tensor, which includes up to `general.alignment` bytes of padding: that error is a few bytes per
expert, far below a 4 KiB page, so it doesn't matter for page sampling.

Layouts are cached in ~\\.pipoai-brain\\probe\\layout-<name>-<size>-<mtime>.json, so a model is
parsed once (~0.2 s) and the probe starts instantly afterwards.

Usage: python gguf_map.py <model.gguf>     # prints a per-layer summary
"""
import json
import re
import struct
import sys
from pathlib import Path

CACHE = Path.home() / ".pipoai-brain" / "probe"
_SCALAR = {0: '<B', 1: '<b', 2: '<H', 3: '<h', 4: '<I', 5: '<i', 6: '<f', 7: '<?', 10: '<Q', 11: '<q', 12: '<d'}
# ggml type ids -> names (only for display)
GGML_TYPES = {0: 'F32', 1: 'F16', 2: 'Q4_0', 3: 'Q4_1', 6: 'Q5_0', 7: 'Q5_1', 8: 'Q8_0', 9: 'Q8_1', 10: 'Q2_K',
              11: 'Q3_K', 12: 'Q4_K', 13: 'Q5_K', 14: 'Q6_K', 15: 'Q8_K', 16: 'IQ2_XXS', 17: 'IQ2_XS',
              18: 'IQ3_XXS', 19: 'IQ1_S', 20: 'IQ4_NL', 21: 'IQ3_S', 22: 'IQ2_S', 23: 'IQ4_XS', 24: 'I8',
              25: 'I16', 26: 'I32', 27: 'I64', 28: 'F64', 29: 'IQ1_M', 30: 'BF16', 34: 'TQ1_0', 35: 'TQ2_0',
              39: 'MXFP4'}
EXPERT_RE = re.compile(r'blk\.(\d+)\.ffn_(gate|up|down|gate_up)_exps\.weight$')


def _read(f, fmt):
    return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]


def _string(f):
    return f.read(_read(f, '<Q')).decode('utf-8', 'replace')


def _value(f, t, keep=True):
    if t in _SCALAR:
        return _read(f, _SCALAR[t])
    if t == 8:
        return _string(f)
    if t == 9:
        it, n = _read(f, '<I'), _read(f, '<Q')
        vals = [_value(f, it, keep) for _ in range(n)]
        return vals if keep and n <= 64 else None      # skip huge arrays (tokenizer vocab)
    raise ValueError(f'unknown GGUF value type {t}')


def parse(path):
    """Read the header: (metadata, tensors). Tensors are dicts sorted by file offset."""
    with open(path, 'rb') as f:
        if f.read(4) != b'GGUF':
            raise ValueError('not a GGUF file')
        _read(f, '<I')
        n_tensors, n_kv = _read(f, '<Q'), _read(f, '<Q')
        meta = {}
        for _ in range(n_kv):
            k = _string(f)
            v = _value(f, _read(f, '<I'))
            if v is not None:
                meta[k] = v
        infos = []
        for _ in range(n_tensors):
            name = _string(f)
            dims = [_read(f, '<Q') for _ in range(_read(f, '<I'))]
            typ = _read(f, '<I')
            infos.append((name, dims, typ, _read(f, '<Q')))
        align = int(meta.get('general.alignment', 32))
        data_start = (f.tell() + align - 1) // align * align
        f.seek(0, 2)
        file_end = f.tell()
    infos.sort(key=lambda x: x[3])
    tensors = []
    for i, (name, dims, typ, rel) in enumerate(infos):
        start = data_start + rel
        end = data_start + infos[i + 1][3] if i + 1 < len(infos) else file_end
        m = re.match(r'blk\.(\d+)\.', name)
        tensors.append({'name': name, 'offset': start, 'size': end - start, 'dims': dims,
                        'type': GGML_TYPES.get(typ, str(typ)), 'layer': int(m.group(1)) if m else -1})
    return meta, tensors


def build_map(path):
    """The compact layout the probe needs: per layer, the dense bytes and each expert tensor's range."""
    meta, tensors = parse(path)
    arch = meta.get('general.architecture', '?')
    n_layers = int(meta.get(f'{arch}.block_count') or (max(t['layer'] for t in tensors) + 1))
    layers = [{'layer': i, 'bytes': 0, 'expert_bytes': 0, 'experts': []} for i in range(n_layers)]
    n_expert = 0
    other = 0
    for t in tensors:
        m = EXPERT_RE.match(t['name'])
        if t['layer'] < 0 or t['layer'] >= n_layers:
            other += t['size']
            continue
        L = layers[t['layer']]
        L['bytes'] += t['size']
        if m and len(t['dims']) == 3:
            ne = int(t['dims'][2])
            n_expert = max(n_expert, ne)
            L['expert_bytes'] += t['size']
            L['experts'].append({'kind': m.group(2), 'offset': t['offset'], 'per_expert': t['size'] // ne,
                                 'n': ne, 'type': t['type']})
    return {
        'file': str(path), 'name': Path(path).name, 'arch': arch,
        'size': Path(path).stat().st_size, 'n_layers': n_layers, 'n_expert': n_expert,
        'n_expert_used': int(meta.get(f'{arch}.expert_used_count') or 0),
        'other_bytes': other,                      # embeddings, output head, final norm
        'layers': layers,
    }


def load_map(path):
    """build_map, cached on disk by file name, size and mtime."""
    p = Path(path)
    st = p.stat()
    key = CACHE / f"layout-{p.stem}-{st.st_size}-{int(st.st_mtime)}.json"
    if key.exists():
        try:
            return json.loads(key.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    m = build_map(p)
    CACHE.mkdir(parents=True, exist_ok=True)
    for old in CACHE.glob(f"layout-{p.stem}-*.json"):
        old.unlink(missing_ok=True)
    key.write_text(json.dumps(m), encoding='utf-8')
    return m


if __name__ == '__main__':
    m = build_map(sys.argv[1])
    GiB = 2 ** 30
    exp = sum(L['expert_bytes'] for L in m['layers'])
    tot = sum(L['bytes'] for L in m['layers']) + m['other_bytes']
    print(f"{m['name']}: arch {m['arch']}, {m['n_layers']} layers, {m['n_expert']} experts "
          f"({m['n_expert_used']} used per token), expert weights {exp / GiB:.2f} of {tot / GiB:.2f} GiB")
    for L in m['layers'][:2] + m['layers'][-1:]:
        kinds = ', '.join(f"{e['kind']} {e['type']} {e['per_expert'] / 2 ** 20:.2f} MiB/expert" for e in L['experts'])
        print(f"  layer {L['layer']:2d}: {L['bytes'] / 2 ** 20:7.1f} MiB  {kinds or 'dense'}")
