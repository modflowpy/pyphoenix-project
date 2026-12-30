"""Prototype: text the same as `repr`'s from pyarrow, for arrays and WEL rows,
patching the values the two write differently. Checks the text, then times it."""
import os, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import numpy as np, pyarrow as pa, pyarrow.compute as pc
from flopy4.mf6.codec.writer.filters import data2lines
print("cores", os.cpu_count())
def strings(a):
    s = pc.cast(pa.array(a), pa.string())
    if a.dtype.kind != "f": return s
    m = np.abs(a); odd = ~((m >= 1e-3) & (m < 1e9)) | (a == np.floor(a))
    if odd.any():
        s = pc.replace_with_mask(s, pa.array(odd), pa.array(list(map(repr, a[odd].tolist())), pa.string()))
    return s
def table(a2):
    n, w = a2.shape
    rows = pc.binary_join(pa.ListArray.from_arrays(pa.array(np.arange(0, n*w+1, w), pa.int32()), strings(a2.ravel())), " ")
    return pc.binary_join(pa.ListArray.from_arrays(pa.array([0, n], pa.int32()), rows), "\n")[0].as_py()
def rep(a2): return "\n".join(" ".join(map(repr, r)) for r in a2.tolist())
def ordered(f, items, t):
    """Results in order, with at most 2t in flight."""
    if t == 1: yield from map(f, items); return
    items = iter(items)
    with ThreadPoolExecutor(t) as ex:
        q = deque(ex.submit(f, x) for x in islice(items, 2*t))
        while q:
            yield q.popleft().result()
            for x in islice(items, 1): q.append(ex.submit(f, x))
rng = np.random.default_rng(0)
# agreement: random bit patterns, powers of ten and neighbours, specials
bits = rng.integers(0, 2**64, 2_000_000, dtype=np.uint64).view(np.float64)
p = 10.0 ** np.arange(-320, 309); edges = np.concatenate([p, np.nextafter(p, 0), np.nextafter(p, np.inf), -p, [0., -0., np.nan, np.inf, -np.inf, 1e30, -1e30, 3e30]])
wide = np.sign(rng.random(3_000_000)-.5) * 10**rng.uniform(-8, 18, 3_000_000)
for n, a in (("bits", bits), ("edges", edges), ("wide", wide)):
    got = strings(a).to_pylist(); want = list(map(repr, a.tolist()))
    bad = [(g, w) for g, w in zip(got, want) if g != w]; print("agree", n, len(a), "bad", len(bad), bad[:3])
N = (5000, 1000)
data = {"random": rng.random(N), "lognormal k": np.exp(rng.normal(0, 4, N)), "round 2dp": np.round(rng.random(N)*100, 2), "all whole": np.floor(rng.random(N)*100), "zeros+": np.where(rng.random(N) < .5, 0., rng.random(N))}
for n, a in data.items():
    bs = [a[i:i+65] for i in range(0, len(a), 65)]
    t = time.perf_counter(); want = [rep(b) for b in bs]; r = time.perf_counter()-t; line = f"array {n:<12} repr {r:.2f} s"
    for th in (1, 2, 4, 8):
        t = time.perf_counter(); out = list(ordered(table, bs, th)); line += f"  {th}T {time.perf_counter()-t:.2f}"
        assert out == want
    print(line, flush=True)
n = 800_000; cols = [rng.integers(1, 11, n), rng.integers(1, 501, n), rng.integers(1, 1001, n), rng.random(n)]
def plain(cs):
    return "".join([" " + " ".join(map(str, r)) + "\n" for r in zip(*(c.tolist() for c in cs))])
def arrow(cs):
    k = len(cs[0]); ss = [strings(c) for c in cs]
    rows = pc.binary_join_element_wise(*ss, " ")
    return " " + pc.binary_join(pa.ListArray.from_arrays(pa.array([0, k], pa.int32()), rows), "\n ")[0].as_py() + "\n"
bs = [[c[i:i+10_000] for c in cols] for i in range(0, n, 10_000)]
t = time.perf_counter(); want = [s for b in bs for s in data2lines(zip(*(c.tolist() for c in b)))]; print(f"lists now {time.perf_counter()-t:.2f} s")
t = time.perf_counter(); out = [plain(b) for b in bs]; print(f"lists plain str, no dependency {time.perf_counter()-t:.2f} s", out == want)
for th in (1, 2, 4, 8):
    t = time.perf_counter(); out = list(ordered(arrow, bs, th)); print(f"lists arrow {th}T {time.perf_counter()-t:.2f} s", out == want)
