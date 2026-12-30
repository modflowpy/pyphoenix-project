"""MF6 runs a WEL of 25,000 rows, with an empty period, inline, open/close and
binary: each terminates normally with the same heads. list_mf6.py <dir> <mf6>"""
import hashlib, subprocess, sys, warnings; warnings.simplefilter("ignore")
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Chd, Dis, Gwf, Ic, Npf, Oc, Wel
from flopy4.mf6.ims import Ims
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.tdis import Tdis
from flopy4.mf6.utils.time import Time
from flopy4.mf6.write_context import WriteContext
root, mf6 = Path(sys.argv[1]), sys.argv[2]
n = 25_000; rng = np.random.default_rng(0); out = {}
for fmt in (None, "open/close", "binary"):
    ws = root / str(fmt).replace("/", "_"); ws.mkdir(parents=True, exist_ok=True)
    cells = np.random.default_rng(1).permutation(200 * 200)[:n]
    def t(s): return ItemTable(Wel.StressPeriodData, {"cellid": np.column_stack([np.zeros(n, int), cells // 200, cells % 200]), "q": s * np.random.default_rng(2).random(n)}, n)
    gwf = Gwf(name="m", dis=Dis(nlay=1, nrow=200, ncol=200, delr=10.0, delc=10.0, top=10.0, botm=0.0))
    Ic(parent=gwf, strt=5.0); Npf(parent=gwf, k=10.0)
    Chd(parent=gwf, stress_period_data={0: [[(0, 0, 0), 5.0]]})
    Wel(parent=gwf, stress_period_data={0: t(1e-3), 1: [], 2: t(-1e-3)})
    Oc(parent=gwf, head_file="m.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL")]})
    sim = Simulation(name="s", tdis=Tdis.from_time(Time(perlen=[1.0] * 3, nstp=[1] * 3, tsmult=[1.0] * 3)), models=[gwf], solutiongroup=[Ims(linear_acceleration="cg")], workspace=ws)
    sim.write(context=WriteContext(list_format=fmt))
    r = subprocess.run([mf6], cwd=ws, capture_output=True, text=True)
    hds = next(ws.glob("*.hds"), None)
    h = None if hds is None else np.frombuffer(hds.read_bytes(), np.uint8)
    print(fmt, "normal" if "Normal termination" in r.stdout else r.stdout[-600:], None if h is None else hashlib.md5(h.tobytes()).hexdigest()[:8], sorted(p.name for p in ws.glob("*wel*")))
