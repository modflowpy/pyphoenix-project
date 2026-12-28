"""Where the writer's time goes: 5M random floats inline, then 800k WEL rows.
writer_profile.py <dir>"""
import cProfile, pstats, sys
from pathlib import Path
import numpy as np, xarray as xr
from flopy4.mf6.codec.writer import dump
from flopy4.mf6.gwf import Wel
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.write_context import WriteContext
ws = Path(sys.argv[1]); rng = np.random.default_rng(0); c = WriteContext()
def prof(f):
    p = cProfile.Profile(); p.runcall(f); pstats.Stats(p).strip_dirs().sort_stats("tottime").print_stats(12)
a = xr.DataArray(rng.random((10, 500, 1000)), dims=("nlay", "nrow", "ncol"))
def arrays():
    with (ws / "m.npf").open("w") as f: dump({"griddata": {"k": a}}, f, c)
prof(arrays)
cls = Wel(stress_period_data={0: [[(0, 0, 0), 1.0]]}).stress_period_data[0].item_cls
N = 200_000
spd = {k: ItemTable(cls, {"cellid": np.column_stack([rng.integers(0, 10, N), rng.integers(0, 500, N), rng.integers(0, 1000, N)]), "q": rng.random(N)}, N) for k in range(4)}
wel = Wel(stress_period_data=spd); wel.filename = str(ws / "m.wel")
prof(lambda: wel.write(context=c))
