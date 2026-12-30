"""A griddata constant kept as one value: memory and time to build, read, and look up dims."""
import timeit, tracemalloc, warnings
warnings.simplefilter("ignore")
import numpy as np
from flopy4.mf6.gwf import Dis, Gwf, Ic, Npf, Sto
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.tdis import Tdis

def build(nlay=10, nrow=1000, ncol=1000):
    n = {"nlay": nlay, "nrow": nrow, "ncol": ncol, "ncpl": nrow * ncol, "nodes": nlay * nrow * ncol}
    gwf = Gwf(name="m", dis=Dis(nlay=nlay, nrow=nrow, ncol=ncol, delr=1.0, delc=1.0, top=1.0, botm=0.0, idomain=1))
    Ic(parent=gwf, dims=n, strt=1.0); Npf(parent=gwf, dims=n, icelltype=0, k=1.0); Sto(parent=gwf, dims=n, iconvert=0, ss=1e-5, sy=0.1)
    return gwf

build(1, 2, 2)
tracemalloc.start(); gwf = build(); print(f"build 10M cells: peak {tracemalloc.get_traced_memory()[1]/1e6:.2f} MB"); tracemalloc.stop()
def t(label, f, n=200): print(f"{label}: {min(timeit.repeat(f, number=n, repeat=3))/n*1e6:.1f} us")
t("build", lambda: build(1, 10, 10), 20)
t("npf.k (constant)", lambda: gwf.npf.k)
gwf.npf.k33 = np.ones(10_000_000); t("npf.k33 (array)", lambda: gwf.npf.k33)
t("dis.top (constant)", lambda: gwf.dis.top)
t("resolve_dims()", lambda: gwf.npf.resolve_dims())
