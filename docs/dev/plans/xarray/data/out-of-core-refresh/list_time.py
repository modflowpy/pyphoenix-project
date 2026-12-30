"""Time, peak and file digest of writing WEL rows: a numeric table, one with
boundnames, and Items; one period or four; inline, open/close, binary.
list_time.py <dir> [rows per period]"""
import hashlib, sys, time, tracemalloc
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Wel
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.write_context import WriteContext

ws = Path(sys.argv[1]); ws.mkdir(parents=True, exist_ok=True)
N = int(sys.argv[2]) if len(sys.argv) > 2 else 200_000
rng = np.random.default_rng(0)
probe = Wel(stress_period_data={0: [[(0, 0, 0), 1.0]]})
Row = type(probe.stress_period_data[0]).__name__, probe.stress_period_data[0]
cls = Row[1].item_cls if isinstance(Row[1], ItemTable) else type(Row[1][0])
if cls.__name__ == "cls": raise SystemExit("bad class")
print("rows class", cls.__qualname__, "held as", Row[0])

def table(names=False):
    cols = {"cellid": np.column_stack([rng.integers(0, 10, N), rng.integers(0, 500, N), rng.integers(0, 1000, N)]),
            "q": rng.random(N)}
    if names:
        cols["boundname"] = np.array([f"well{i % 100}" for i in range(N)], dtype=object)
    return ItemTable(cls, cols, N)

def digest():
    h = hashlib.md5()
    for p in sorted(ws.iterdir()): h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:8]

for kind in ("table", "names", "items"):
    for nper in (1, 4):
        if kind == "items" and nper == 4: continue
        spd = {k: table(kind == "names") for k in range(nper)}
        if kind == "items": spd = {k: t.to_items() for k, t in spd.items()}
        wel = Wel(boundnames=kind == "names" or None, stress_period_data=spd); wel.filename = str(ws / "m.wel")
        for fmt in ("internal", "open/close", "binary"):
            for p in ws.iterdir(): p.unlink()
            c = WriteContext(list_format=None if fmt == "internal" else fmt)
            ts = []
            for _ in range(3): t = time.perf_counter(); wel.write(context=c); ts.append(time.perf_counter() - t)
            tracemalloc.start(); wel.write(context=c); p = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
            print(f"{kind:<6} {nper} per {fmt:<11}{min(ts):6.2f} s  peak {p/1e6:7.1f} MB  {digest()}", flush=True)
