"""Which dask arrays the writer computes for a grid package's periods,
against the ones the package holds."""
import sys
from pathlib import Path

import dask.array as da
import numpy as np

import flopy4.mf6.lazy as lazy
from flopy4.mf6.gwf import Dis, Gwf, Rivg

seen = []
orig = lazy.Bands._read


def _read(self, start, stop):
    if self._lazy:
        seen.append((self._data.name, self._data.shape, start, stop))
    return orig(self, start, stop)


lazy.Bands._read = _read
fmt = sys.argv[1] if len(sys.argv) > 1 else None
out = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/band_names")
dis = Dis(nlay=2, nrow=3, ncol=4, botm=np.array([-1.0, -2.0]))
gwf = Gwf(name="m", workspace=out, dis=dis, dims={"nper": 2})
a = da.from_array(np.ones(24), chunks=6)
b = da.from_array(np.full(24, 2.0), chunks=6)
riv = Rivg(parent=gwf, filename="m.rivg", stage={0: a, 1: b}, cond={0: a}, rbot={0: a})
print("held:", {f: {k: v.name for k, v in getattr(riv, f).items()} for f in ("stage", "cond", "rbot")})
print({k: v.name for k, v in riv._period_dict(next(f for f in riv._period_array_fields() if f.name == "stage")).items()})
from flopy4.mf6.write_context import WriteContext
ctx = WriteContext(array_format=fmt) if fmt else None
riv.write(context=ctx) if ctx else riv.write()
for s in seen:
    print(s)
