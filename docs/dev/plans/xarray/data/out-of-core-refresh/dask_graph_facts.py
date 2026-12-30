"""Finding a lazy array's reader in its dask graph."""
import copy, pickle
import dask, dask.array as da, numpy as np
print(dask.__version__)
class R:
    shape, dtype, ndim = (6,), np.dtype(float), 1
    def __getitem__(self, k): print("   read", k); return np.arange(6.)[k]
a = da.from_array(R(), chunks=((2, 2, 2),), name="mf6-x", meta=np.empty(0))
def show(tag, x):
    print(tag, x.name, {n: [type(v).__name__ + ":" + type(getattr(v, "value", None)).__name__ for v in (l.values() if len(l) < 4 else [])] for n, l in x.dask.layers.items()})
show("loaded", a); show("times 2", a * 2); show("reshape", a.reshape(3, 1, 2)); print(a.reshape(3, 1, 2).chunks)
show("optimized", dask.optimize(a * 2)[0]); show("one chunk optimized", dask.optimize(da.from_array(R(), chunks=-1, name="mf6-y") * 2)[0])
show("copied", copy.deepcopy(a)); b = a.copy(); b[0] = 5; show("set", b)
a[3].compute(); a[::2].compute(); a[[0, 5]].compute(); a.reshape(3, 1, 2)[1].compute()
