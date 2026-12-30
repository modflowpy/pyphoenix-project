"""Facts behind the lazy-load design: lazy_load_facts.py <dir>"""
import os, sys
from pathlib import Path
import dask.array as da, numpy as np
from flopy4.mf6.gwf import Npf
p = Path(sys.argv[1]) / "k.bin"; shape = (2, 3, 4)
np.ones(shape).tofile(p)
class Reader:
    shape, dtype, ndim = shape, np.dtype(float), 3
    def __getitem__(self, key): return np.fromfile(p).reshape(shape)[key]
def make(): return da.from_array(Reader(), chunks=(1, 3, 4), name="file-k")
npf = Npf(dims=dict(nlay=2, nrow=3, ncol=4, nodes=24), icelltype=0, k=make())
print("held as", type(npf.k), "name kept", getattr(npf.k, "name", getattr(getattr(npf.k, "data", None), "name", None)))
before = npf.k.name
npf.k[0] = 5
print("setitem: lazy still", hasattr(npf.k, "compute"), "first", np.asarray(npf.k)[0, 0, 0], "name changed", npf.k.name != before)
k = make() * 2
print("k * 2 before", k.compute().max())
t = p.with_suffix(".tmp"); k.compute().tofile(t); os.replace(t, p)
print("k * 2 after replacing its source with itself", k.compute().max())
x = make()
print("same ops, same name", x[0].name == make()[0].name, x.reshape(-1).name == make().reshape(-1).name)
