"""Time and peak of loading and writing WEL lists, a file per period.
lazy_list_scale.py <dir> <make|eager|lazy|lazy-edit> <text|binary> [nper] [rows per period]"""
import sys, time, resource, shutil, warnings
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Wel
from flopy4.mf6.lazy_list import LazyTable
warnings.simplefilter("ignore")
root, mode, kind = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
NPER = int(sys.argv[4]) if len(sys.argv) > 4 else 20
N = int(sys.argv[5]) if len(sys.argv) > 5 else 500_000
ws = root / f"{kind}{NPER}"; ext = "bin" if kind == "binary" else "txt"
DIMS = {"nlay": 10, "nrow": 500, "ncol": 1000, "ncpl": 500000, "nodes": 5000000}
rss = lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
if mode == "make":
    ws.mkdir(parents=True, exist_ok=True); rng = np.random.default_rng(0)
    tag = " (BINARY)" if kind == "binary" else ""
    for k in range(NPER):
        rec = np.empty(N, dtype=[("c", "<i4", 3), ("q", "<f8")])
        rec["c"] = np.column_stack([rng.integers(1, m, N) for m in (10, 500, 1000)]); rec["q"] = rng.random(N)
        if kind == "binary": rec.tofile(ws / f"p{k}.bin")
        else:
            with open(ws / f"p{k}.txt", "w") as f:
                f.writelines(f"  {a} {b} {c} {v!r}\n" for (a, b, c), v in zip(rec["c"].tolist(), rec["q"].tolist()))
    (ws / "m.wel").write_text(f"BEGIN DIMENSIONS\nMAXBOUND {N}\nEND DIMENSIONS\n" + "".join(
        f"BEGIN PERIOD {k+1}\nOPEN/CLOSE p{k}.{ext}{tag}\nEND PERIOD {k+1}\n" for k in range(NPER)))
    raise SystemExit
out = root / "out"; shutil.rmtree(out, ignore_errors=True); out.mkdir()
base = rss(); t = time.perf_counter()
wel = Wel.load(ws / "m.wel", dims=DIMS, chunks=None if mode == "eager" else "auto"); t1 = time.perf_counter(); p1 = rss()
if mode == "lazy-edit":
    for k, old in list(wel.stress_period_data.items()):
        def read(a, b, old=old):
            c = old[a:b].columns; return {**c, "q": c["q"] * 2}
        wel.stress_period_data[k] = LazyTable(Wel.StressPeriodData, len(old), read)
wel.filename = str(out / "m.wel"); t2 = time.perf_counter(); wel.write(); t3 = time.perf_counter()
print(f"{kind:<7}{mode:<10} {NPER} x {N}: load {t1-t:.2f} s, write {t3-t2:.2f} s, RSS before {base:.0f}, loaded {p1:.0f}, peak {rss():.0f} MB", flush=True)
