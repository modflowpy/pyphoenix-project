"""What an OPEN/CLOSE list costs to load eagerly, what a checking pass over
a text file costs, and what MF6 models' list files hold.
lazy_list_facts.py <dir> [rows]"""
import sys, time, tracemalloc, resource
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Wel
from flopy4.mf6.load_context import LoadContext

ws = Path(sys.argv[1]); ws.mkdir(parents=True, exist_ok=True)
N = int(sys.argv[2]) if len(sys.argv) > 2 else 1_000_000
rng = np.random.default_rng(0)
cells = np.column_stack([rng.integers(1, 10, N), rng.integers(1, 500, N), rng.integers(1, 1000, N)])
q = rng.random(N)
rec = np.empty(N, dtype=[("c", "<i4", 3), ("q", "<f8")]); rec["c"] = cells; rec["q"] = q
rec.tofile(ws / "b.bin")
with open(ws / "t.txt", "w") as f:
    f.writelines(f"  {a} {b} {c} {v!r}\n" for (a, b, c), v in zip(cells.tolist(), q.tolist()))
for name, tag in (("b.bin", " (BINARY)"), ("t.txt", "")):
    (ws / "m.wel").write_text(f"BEGIN DIMENSIONS\nMAXBOUND {N}\nEND DIMENSIONS\nBEGIN PERIOD 1\nOPEN/CLOSE {name}{tag}\nEND PERIOD 1\n")
    d = {"nlay": 10, "nrow": 500, "ncol": 1000, "ncpl": 500000, "nodes": 5000000}
    t = time.perf_counter(); w = Wel.load(ws / "m.wel", dims=d); t = time.perf_counter() - t
    print(name, f"{(ws/name).stat().st_size/1e6:.0f} MB, eager load {t:.2f} s, peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1e6:.0f} MB", type(w.stress_period_data[0]).__name__, {k:(c.dtype,c.shape) for k,c in w.stress_period_data[0].columns.items()})
    del w
OK = np.zeros(256, bool); OK[list(b"0123456789+-.eE \t\r\n")] = True
SP = np.zeros(256, bool); SP[[9, 10, 13, 32]] = True
t = time.perf_counter(); lines = 0; good = True
with open(ws / "t.txt", "rb") as f:
    while True:
        b = f.read(1 << 22) + f.readline()
        if not b: break
        a = np.frombuffer(b, np.uint8); good &= bool(OK[a].all())
        s = SP[a]; start = np.empty_like(s); start[0] = not s[0]; np.greater(s[:-1], s[1:], out=start[1:])
        nl = np.flatnonzero(a == 10) + 1; nl = np.concatenate(([0], nl[nl < a.size])); lines += (np.add.reduceat(start, nl, dtype=np.int32) > 0).sum()
print(f"text pass {time.perf_counter()-t:.2f} s, {lines} rows, all numbers: {good}")
