"""How scalar griddata behaves today, and as a broadcast view or a bare scalar."""
import sys, tempfile, tracemalloc, warnings
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Gwf, Npf
from flopy4.mf6.utils.grid import StructuredGrid
from flopy4.mf6.write_context import WriteContext
warnings.simplefilter("ignore")
NL, NR, NC = 8, 300, 400
S = (NL, NR, NC)
def make(**kw):
    grid = StructuredGrid(nlay=NL, nrow=NR, ncol=NC, delr=np.ones(NC), delc=np.ones(NR), top=np.ones((NR, NC)), botm=np.stack([np.full((NR, NC), -i - 1.0) for i in range(NL)]))
    dims = {"nper": 1, **grid.dims}
    gwf = Gwf(name="m", dis=grid, dims=dims)
    return Npf(parent=gwf, dims=dims, **kw)
def attempt(label, f):
    try: r = f(); print(f"  {label}: ok {r if r is not None else ''}")
    except Exception as e: print(f"  {label}: {type(e).__name__}: {str(e)[:150]}")
def edit(n): n.icelltype[0] = 1; return np.unique(np.asarray(n.icelltype)).tolist()
def out(n, ctx=None):
    d = Path(tempfile.mkdtemp(dir=sys.argv[1])); n.filename = str(d / "x.npf")
    n.write(context=ctx) if ctx else n.write()
    return d
def text(n, ctx=None):
    d = out(n, ctx); s = (d / "x.npf").read_text().splitlines()
    i = next(i for i, l in enumerate(s) if l.strip().lower().startswith("icelltype"))
    return [l.strip()[:40] for l in s[i:i + 2]]
def peak(n):
    out(n); tracemalloc.start(); out(n); p = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
    return f"{p/1e6:.2f} MB"
def probe(name, prep):
    print(name)
    n = make(icelltype=0, k=1.0); prep(n)
    v = n.icelltype
    print("  type", type(v).__name__, "shape", getattr(v, "shape", None), "strides", getattr(getattr(v, "values", v), "strides", None))
    attempt("write", lambda: text(n)); attempt("write internal", lambda: text(n, WriteContext(array_format="internal"))); attempt("write binary", lambda: text(n, WriteContext(array_format="binary"))); attempt("write peak", lambda: peak(n))
    attempt("to_xarray", lambda: type(n.to_xarray()).__name__)
    attempt("equals full", lambda: n == make(icelltype=0, k=1.0))
    attempt("in-place edit", lambda: edit(n))
probe("today (np.full)", lambda n: None)
def bc(n):
    for f, v in (("icelltype", np.int64(0)), ("k", 1.0)): n.__dict__[f] = np.broadcast_to(np.asarray(v), n.__dict__[f].shape)
probe("broadcast view", bc)
def sc(n): n.__dict__["icelltype"] = 0; n.__dict__["k"] = 1.0
probe("bare scalar", sc)
print("assignment after construction")
n = make(icelltype=0, k=1.0)
n.icelltype = 1; print("  icelltype = 1 gives", type(n.icelltype).__name__, getattr(n.icelltype, "shape", None))

print("loaded from CONSTANT")
d = out(make(icelltype=0, k=1.0))
for label, kw in (("without dims", {}), ("with dims", {"dims": {"nlay": NL, "nrow": NR, "ncol": NC, "ncpl": NR*NC, "nodes": NL*NR*NC}})):
    attempt(label, lambda: (lambda v: (type(v).__name__, getattr(v, "shape", None)))(Npf.load(d / "x.npf", **kw).icelltype))
