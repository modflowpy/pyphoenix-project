"""A LAYERED NPF K, a file per layer and a CONSTANT, loaded lazily and
written again: lazy_npf_layers.py <empty dir>"""
import sys
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Npf
from flopy4.mf6.lazy_load import ArrayFile
from flopy4.mf6.write_context import WriteContext
ws = Path(sys.argv[1]); ws.mkdir(parents=True); out = ws / "out"; out.mkdir()
for k in (1, 3): (ws / f"k{k}.txt").write_text(" ".join(str(k + i / 10) for i in range(6)))
(ws / "m.npf").write_text("BEGIN GRIDDATA\n ICELLTYPE\n CONSTANT 0\n K LAYERED\n OPEN/CLOSE k1.txt\n CONSTANT 2.0\n OPEN/CLOSE k3.txt\nEND GRIDDATA\n")
read, n = ArrayFile.read, []
ArrayFile.read = lambda self, a, b: n.append(self.path.name) or read(self, a, b)
npf = Npf.load(ws / "m.npf", dims=dict(nlay=3, nrow=2, ncol=3, ncpl=6, nodes=18), chunks="auto")
print("load reads", n); npf.filename = out / "m.npf"; npf.write()
print("write reads", n); print((out / "m.npf").read_text()); print(sorted(p.name for p in out.iterdir()))
npf.k[:6] = 7.5; npf.filename = ws / "m.npf"; npf.write(); print((ws / "m.npf").read_text())
