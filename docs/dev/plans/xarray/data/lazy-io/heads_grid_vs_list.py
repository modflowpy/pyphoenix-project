"""MF6 heads from a model's grid and list forms, from an iMOD Python dump.

    pixi run -e dev python <this dir>/heads_grid_vs_list.py DUMP OUT [SUBSET]

Run from the bench-check worktree, with mf6 on PATH. Writes and runs both
forms under OUT and says whether their heads files are identical.
"""

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from _dump import build  # noqa: E402

from flopy4.mf6.write_context import WriteContext  # noqa: E402

dump, out = sys.argv[1], Path(sys.argv[2])
subset = float(sys.argv[3]) if len(sys.argv) > 3 else 0.05
heads = {}
for form in ("grid", "list"):
    ws = out / form
    sim = build(dump, ws, form, "dask", subset)
    sim.write(context=WriteContext(array_format="binary", list_format="binary"))
    t = time.perf_counter()
    sim.run()
    print(f"{form}: ran in {time.perf_counter() - t:.0f} s", flush=True)
    files = sorted(ws.rglob("*.hds"))
    heads[form] = files[0].read_bytes() if files else None
    if not files:
        print(f"{form}: no heads; files: {sorted(p.name for p in ws.iterdir())}")

if heads["grid"] is not None and heads["list"] is not None:
    print("identical bytes:", heads["grid"] == heads["list"])
    print("heads file size:", len(heads["grid"]))
    print("nonzero heads bytes:", np.count_nonzero(np.frombuffer(heads["grid"], dtype=np.uint8)))
