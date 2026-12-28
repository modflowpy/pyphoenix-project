"""Time and peak memory of loading a model and writing it to another
directory, eager or lazy: lazy_scale.py <dir> <eager|lazy|lazy-edit> [nlay]"""
import resource, sys, time, shutil
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Npf
root, how, nlay = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 50
nrow = ncol = 1000; nodes = nlay * nrow * ncol
ws = root / f"ws{nlay}"; out = root / "out"
if not ws.exists():
    ws.mkdir(parents=True)
    for name in ("k", "k33"):
        with (ws / f"{name}.bin").open("wb") as f:
            f.write(bytes(52))
            for k in range(nlay): (np.random.default_rng(k).random(nrow * ncol) + k).tofile(f)
    with (ws / "i.bin").open("wb") as f: f.write(bytes(52)); np.zeros(nodes, "<i4").tofile(f)
    (ws / "m.npf").write_text("BEGIN GRIDDATA\n ICELLTYPE\n OPEN/CLOSE i.bin (BINARY)\n K\n OPEN/CLOSE k.bin (BINARY)\n K33\n OPEN/CLOSE k33.bin (BINARY)\nEND GRIDDATA\n")
    print("made"); sys.exit()
shutil.rmtree(out, ignore_errors=True); out.mkdir()
base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
t0 = time.perf_counter()
npf = Npf.load(ws / "m.npf", dims=dict(nlay=nlay, nrow=nrow, ncol=ncol, ncpl=nrow * ncol, nodes=nodes), chunks=None if how == "eager" else "auto")
t1 = time.perf_counter()
if how == "lazy-edit": npf.k = npf.k * 2
npf.filename = out / "m.npf"; npf.write()
t2 = time.perf_counter()
print(f"{how:9} nlay {nlay}: load {t1 - t0:.2f} s, write {t2 - t1:.2f} s, peak +{(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - base) / 1e6:.0f} MB")
