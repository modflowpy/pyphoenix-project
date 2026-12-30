"""Prototype: store a scalar as given; reading the attribute gives a broadcast view once the grid is known."""
import sys, tempfile, tracemalloc, warnings
from pathlib import Path
import attrs, numpy as np
from flopy4.mf6.gwf import Gwf, Npf
from flopy4.mf6.package import Package
from flopy4.mf6.package import period_shape
from flopy4.mf6.utils.grid import StructuredGrid
warnings.simplefilter("ignore")
resolving = False  # dimension lookup reads every field: give it the stored value
class OnGrid:
    def __init__(self, f): self.f = f
    def __set__(self, obj, v): obj.__dict__[self.f.name] = v
    def __get__(self, obj, cls=None):
        if obj is None: return self
        global resolving
        v = obj.__dict__[self.f.name]
        if resolving: return v
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            resolving = True
            try: shape = period_shape(obj, self.f)
            finally: resolving = False
            return np.asarray(v) if shape is None else np.broadcast_to(np.asarray(v), shape)
        return v
print("slots:", hasattr(Npf, "__slots__"), "| own __setattr__:", [c.__name__ for c in Npf.__mro__ if "__setattr__" in vars(c)][:3])
old = Package._broadcast_griddata
def no_scalars(self, fields, dims):
    keep = {f.name: self.__dict__[f.name] for f in fields if f.metadata.get("block") == "griddata" and isinstance(self.__dict__.get(f.name), (int, float))}
    old(self, fields, dims); self.__dict__.update(keep)
Package._broadcast_griddata = no_scalars
for f in attrs.fields(Npf):
    if f.metadata.get("block") == "griddata" and f.metadata.get("shape"): setattr(Npf, f.name, OnGrid(f))
NL, NR, NC = 8, 300, 400
grid = StructuredGrid(nlay=NL, nrow=NR, ncol=NC, delr=np.ones(NC), delc=np.ones(NR), top=np.ones((NR, NC)), botm=np.stack([np.full((NR, NC), -i - 1.0) for i in range(NL)]))
dims = {"nper": 1, **grid.dims}
def attempt(label, f):
    try: print(f"  {label}: {f()}")
    except Exception as e: print(f"  {label}: {type(e).__name__}: {e}")
def show(name, n):
    print(name, "| stored", n.__dict__["k"])
    attempt("k.shape", lambda: n.k.shape); attempt("k[0]", lambda: n.k[0]); attempt("k.mean()", lambda: n.k.mean())
    attempt("k[0] = 5", lambda: n.k.__setitem__(0, 5.0))
alone = Npf(icelltype=0, k=1.0); show("no grid", alone)
gwf = Gwf(name="m", dis=grid, dims=dims, npf=alone); show("same object, attached", alone)
gwf2 = Gwf(name="m", dis=grid, dims=dims)
tracemalloc.start(); n = Npf(parent=gwf2, dims=dims, icelltype=0, k=1.0); n.k; print(f"built with dims: peak {tracemalloc.get_traced_memory()[1]/1e6:.2f} MB"); tracemalloc.stop()
show("built with dims", n)
d = Path(tempfile.mkdtemp(dir=sys.argv[1])); n.filename = str(d / "x.npf"); attempt("write", lambda: (n.write(), (d / "x.npf").read_text().split())[1])
n.k = n.k.copy(); n.k[0] = 5.0; print("  after k = k.copy(); k[0] = 5:", n.k[:2])
