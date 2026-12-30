"""Formatters against `repr`, on 5M values in 64k batches: time, and whether
the text is the same."""
import time
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pyarrow as pa, pyarrow.compute as pc
B = 2**16; rng = np.random.default_rng(0); N = 5_000_000
def rep(a): return " ".join(map(repr, a.tolist()))
def arrow(a): return pc.binary_join(pa.ListArray.from_arrays(pa.array([0, len(a)], pa.int32()), pc.cast(pa.array(a), pa.string())), " ")[0].as_py()
def numpy_s(a): return " ".join(a.astype("U").tolist())
fs = {"repr": rep, "pyarrow": arrow, "numpy U": numpy_s}
data = {"random": rng.random(N) + 1e-4, "lognormal k": np.exp(rng.normal(0, 4, N)), "round": np.round(rng.random(N) * 100, 2),
        "1% tiny": np.where(rng.random(N) < .01, 1e-7, rng.random(N) + 1e-4)}
for dn, a in data.items():
    bs = [a[i:i+B] for i in range(0, N, B)]; want = None
    for n, f in fs.items():
        line = f"{dn:<12}{n:<10}"
        for t in (1, 4):
            t0 = time.perf_counter()
            if t == 1: out = [f(b) for b in bs]
            else:
                with ThreadPoolExecutor(t) as ex: out = list(ex.map(f, bs))
            line += f"{t}T {time.perf_counter()-t0:6.3f} s  "
        if want is None: want = out
        bad = next(((x, y) for o, w in zip(out, want) for x, y in zip(o.split(), w.split()) if x != y), None)
        exact = all(np.array_equal(np.array(o.split(), float), b) for o, b in zip(out[:5], bs))
        print(line, "same text" if bad is None else f"differs {bad}", "exact" if exact else "NOT EXACT", flush=True)
