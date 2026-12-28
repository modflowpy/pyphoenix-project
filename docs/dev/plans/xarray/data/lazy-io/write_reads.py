"""Where a lazy grid package's write computes its arrays: a stack per compute."""
import traceback
from pathlib import Path
import sys

import dask.array as da
import numpy as np

from flopy4.mf6.constants import FILL_DNODATA as NO
from flopy4.mf6.gwf import Dis, Gwf, Rivg

TWO = np.array([1.0, 1.0, NO, NO])
stacks = {}


def lazy(v):
    def read(b):
        s = "".join(traceback.format_stack(limit=40)[:-1])
        frames = [l for l in s.splitlines() if "flopy4/" in l and "File" in l]
        key = "\n".join(frames)
        stacks[key] = stacks.get(key, 0) + 1
        return b
    return da.from_array(v, chunks=2).map_blocks(read, dtype=float, meta=np.empty(0, float))


dis = Dis(nlay=1, nrow=1, ncol=4, botm=np.array([-1.0]))
gwf = Gwf(name="m", workspace=Path(sys.argv[1]), dis=dis, dims={"nper": 4})
riv = Rivg(parent=gwf, filename="m.rivg", stage={k: lazy(TWO) for k in range(4)}, cond={0: lazy(TWO)}, rbot={0: lazy(TWO)})
stacks.clear()
import dask
with dask.config.set(scheduler="synchronous"):
    riv.write()
for k, n in stacks.items():
    print(n, "\n", k, "\n")
