"""MF6's results for grid period arrays given as numpy and as dask arrays.

python period_mf6.py <scratch dir> <mf6>
"""

import subprocess, sys, tempfile, warnings
from pathlib import Path

import dask.array as da
import flopy
import numpy as np

from flopy4.mf6.constants import FILL_DNODATA as NO
from flopy4.mf6.gwf import Chdg, Dis, Gwf, Ic, Npf, Oc, Rivg, Welg
from flopy4.mf6.ims import Ims
from flopy4.mf6.simulation import Simulation, Tdis
from flopy4.mf6.utils.time import Time

warnings.simplefilter("ignore")
NP, S = 4, (2, 5, 6)


def grid(**cells):
    a = np.full(S, NO)
    for (k, i, j), v in cells.get("c").items():
        a[k, i, j] = v
    return a


wells = {(1, 2, 2): -5.0, (1, 3, 4): -3.0}
cases = {
    "cleared": dict(q={0: grid(c=wells), 1: np.full(S, NO), 3: grid(c={(0, 1, 1): -2.0})}),
    "cleared twice": dict(q={0: np.full(S, NO), 1: grid(c=wells), 2: np.full(S, NO)}),
    "dense": dict(q=np.stack([grid(c=wells), np.full(S, NO), grid(c={(0, 1, 1): -2.0}), np.full(S, NO)])),
    "aux": dict(auxiliary=["m"], q={0: grid(c=wells), 2: np.full(S, NO)}, aux={0: {"m": grid(c=wells)}}),
}
for name, kw in cases.items():
    res = []
    for wrap in (lambda a: a, lambda a: da.from_array(a, chunks=(*[1] * (a.ndim - 2), 5, 6))):
        def conv(v):
            return {k: conv(x) for k, x in v.items()} if isinstance(v, dict) else wrap(v) if isinstance(v, np.ndarray) else v
        ws = Path(tempfile.mkdtemp(dir=sys.argv[1]))
        gwf = Gwf(name="m", dis=Dis(nlay=2, nrow=5, ncol=6, top=10.0, botm=np.array([0.0, -10.0])), dims={"nper": NP})
        Ic(parent=gwf, strt=10.0); Npf(parent=gwf, k=1.0, icelltype=0)
        Chdg(parent=gwf, head={0: grid(c={(0, 0, 0): 10.0, (0, 4, 5): 8.0})})
        Welg(parent=gwf, **{k: conv(v) for k, v in kw.items()})
        st = grid(c={(0, 2, j): 9.0 + j / 10 for j in range(6)})
        st2 = np.where(st != NO, st + 0.5, NO)
        half = {k: wrap(np.where(st != NO, v, NO)) for k, v in (("cond", 3.0), ("rbot", 5.0))}
        Rivg(parent=gwf, stage={0: wrap(st), 2: wrap(st2)}, cond={0: half["cond"]}, rbot={0: half["rbot"]})
        Oc(parent=gwf, budget_file="m.cbc", head_file="m.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL"), ("PRINT", "BUDGET", "ALL")]})
        sim = Simulation(name="s", tdis=Tdis.from_time(Time(perlen=[1.0] * NP, nstp=[1] * NP, tsmult=[1.0] * NP)),
                         models=[gwf], solutiongroup=[Ims(linear_acceleration="cg")], workspace=ws)
        sim.write()
        run = subprocess.run([sys.argv[2]], cwd=ws, capture_output=True, text=True)
        ok = "Normal termination" in run.stdout
        if not ok:
            print(run.stdout[-900:]); break
        h = flopy.utils.HeadFile(ws / "m.hds").get_alldata()
        lst = (ws / "m.lst").read_text() if (ws / "m.lst").exists() else ""
        rows = [l.split() for l in lst.splitlines() if l.strip().startswith(("WELG", "RIVG", "WEL", "RIV"))]
        res.append((h, rows))
    if len(res) == 2:
        print(f"{name}: heads equal {np.array_equal(res[0][0], res[1][0])}, budget rows equal "
              f"{res[0][1] == res[1][1]} ({len(res[0][1])}), heads vary by period {len({x.tobytes() for x in res[0][0]})}")
