"""Fire N scheduled-style requests at once at gateway model "sched"; print where each one ran.
Usage: .venv\\Scripts\\python.exe test_sched_overflow.py [-n 3]
Expect: at most 1 answered by qwen3.5-4b (local), the rest by a cloud model, all within ~10 s first byte."""
import argparse
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

KEY = os.environ.get("GATEWAY_MASTER_KEY") or (Path.home() / ".pipoai-brain" / "gateway.key").read_text().strip()


def one(i, out):
    body = json.dumps({"model": "sched", "stream": False, "max_tokens": 200,
                       "messages": [{"role": "user", "content": "Count from 1 to 60, comma separated."}]}).encode()
    req = urllib.request.Request("http://127.0.0.1:4000/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            j = json.loads(r.read())
            out[i] = (j.get("model"), r.headers.get("x-litellm-model-group"), f"{time.time() - t0:.1f}s")
    except Exception as e:
        out[i] = ("ERROR", str(e)[:200], f"{time.time() - t0:.1f}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=3)
    a = ap.parse_args()
    out = [None] * a.n
    ts = [threading.Thread(target=one, args=(i, out)) for i in range(a.n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    for i, o in enumerate(out):
        print(i, *o)


if __name__ == "__main__":
    main()
