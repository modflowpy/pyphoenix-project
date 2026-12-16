# # Large models
#
# A model's data can be bigger than the computer's memory. Give flopy4 arrays
# and lists that are read or computed a piece at a time, and it creates, writes
# and loads the model without holding all of any of them. This page shows how,
# with a model small enough to run here.
#
# It needs the optional dependencies: `pip install flopy4[optional]`.
#
# MODFLOW 6 itself reads the whole model into memory, so running one this big
# takes a computer with enough, or a model split to run in parallel.

# ### Imports

from pathlib import Path

import dask.array as da
import numpy as np

from flopy4.mf6.gwf import Chd, Dis, Gwf, Ic, Npf, Oc, Rcha, Wel
from flopy4.mf6.ims import Ims
from flopy4.mf6.lazy_list import LazyTable
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.utils.time import Time
from flopy4.mf6.write_context import WriteContext

try:
    workspace = Path(__file__).parent / "large-models"
except NameError:
    workspace = Path.cwd() / "large-models"
workspace.mkdir(exist_ok=True)

# ### Lazy arrays
#
# A [dask](https://docs.dask.org/en/stable/array.html) array is split into
# chunks, each read or computed when it's needed. Any package takes one where it
# takes a numpy array. How much memory a write takes depends on the size of the
# chunks, not the array's, so use a chunk per layer, or smaller ones if a layer
# is big.
#
# These are made from a formula. Yours may come from files: `da.from_zarr`, or
# `xarray.open_dataset(..., chunks=...)` for NetCDF.

nlay, nrow, ncol = 5, 40, 50
shape = (nlay, nrow, ncol)
chunks = (1, nrow, ncol)

layer = da.arange(nlay, chunks=1)[:, None, None]
row = da.arange(nrow, chunks=nrow)[None, :, None]
k = (10.0 / (layer + 1) + row / nrow) * da.ones(shape, chunks=chunks)
botm = -10.0 * (layer + 1) * da.ones(shape, chunks=chunks)
k

# Give a value that's the same in every cell as a number, like `top=0.0` below.
# It takes no memory, and is written as `CONSTANT`.

nper = 3
sim = Simulation(
    name="large-models",
    workspace=workspace,
    tdis=Time(perlen=[1.0] * nper, nstp=[1] * nper),
)
dis = Dis(nlay=nlay, nrow=nrow, ncol=ncol, delr=100.0, delc=100.0, top=0.0, botm=botm)
gwf = Gwf(parent=sim, name="model", dis=dis)
npf = Npf(parent=gwf, k=k, icelltype=0)
Ic(parent=gwf, strt=0.0)
Chd(parent=gwf, stress_period_data={0: [((0, i, 0), 0.0) for i in range(nrow)]})
Oc(parent=gwf, head_file="model.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL")]})
ims = Ims(parent=sim, models=[gwf])

assert isinstance(npf.k, da.Array)  # still not computed

# The same goes for period arrays, like recharge.

rates = da.random.default_rng(0).random((nper, nrow, ncol), chunks=(1, nrow, ncol)) * 1e-3
rcha = Rcha(parent=gwf, recharge={kper: rates[kper] for kper in range(nper)})

# ### Lazy lists
#
# A list takes a `LazyTable` in place of its rows: the package's row class, how
# many rows there are, and a function that gives any range of them by column. It's
# called for up to 10,000 rows at a time, and may be called for the same rows
# again, so it must give the same ones.

nwells = 1500


def wells(start, stop):
    n = np.arange(start, stop)
    cells = np.column_stack([np.full(n.size, nlay - 1), n // ncol, n % ncol])
    return {"cellid": cells, "q": -0.01 * (1 + n % 3)}


wel = Wel(
    parent=gwf,
    stress_period_data={0: LazyTable(Wel.StressPeriodData, nwells, wells)},
)
assert len(wel.stress_period_data[0]) == nwells

# ### Writing
#
# Write large arrays and lists to binary files. They're smaller and faster to
# write than text, and can be read back a piece at a time.

with WriteContext(array_format="binary", list_format="binary"):
    sim.write()

sorted(p.name for p in workspace.iterdir())

# A package with more than one stress array, or auxiliary variables, is checked
# as it's written: each active cell must have a value in all of them, or none.
# That reads them once more, so a lazy stress array is computed twice. If
# computing one is slow, save it first (`da.to_zarr`) and use the saved copy.

# ### Loading
#
# `load()` reads everything into memory. With `chunks`, it leaves arrays in files
# of their own to be read when they're used. `"auto"` gives a chunk per layer,
# and `{"layer": 10}` one per 10 layers.

loaded = Simulation.load(workspace / "mfsim.nam", chunks="auto")
npf = loaded.models[0].npf
npf.k

# A package holds an array like `k` flat, as MODFLOW 6 does. Use `to_xarray()` to
# select by layer, row and column. It stays lazy, so this reads only the third
# layer's values and elevations:

third = npf.to_xarray()["k"].isel(layer=2)
assert isinstance(third.data, da.Array)
assert np.array_equal(third, k[2].compute())

# Period lists in files of their own are lazy too. A slice reads its own rows.

wel = loaded.models[0].wel[0]
rows = wel.stress_period_data[0]
print(len(rows), rows[:2])
assert rows.lazy

# What's lazy depends on the file:
#
# | | Binary | Text |
# |---|---|---|
# | Array | reads only the chunk | reads the whole file, so use a file per layer |
# | List | reads only the rows | reads only the rows, if it has only numbers |
#
# Values written in the package's own file are read at load. So are lists with
# boundnames, time series names or comments, those of packages like SFR whose
# rows are settings, and lists outside period blocks.

# ### Changing a loaded model
#
# Work on a lazy array gives another lazy array. To change a list without reading
# all of it, make a new one from the old one.


def halved(start, stop):
    columns = rows[start:stop].columns
    return {**columns, "q": columns["q"] / 2}


npf.k = npf.k * 2
wel.stress_period_data[0] = LazyTable(Wel.StressPeriodData, len(rows), halved)

# Writing to another directory copies the files of what hasn't changed, without
# reading their values.

loaded.workspace = workspace / "changed"
loaded.write()

changed = Simulation.load(loaded.workspace / "mfsim.nam", chunks="auto").models[0]
assert np.array_equal(changed.npf.k.compute(), 2 * k.ravel().compute())
assert np.array_equal(changed.wel[0].stress_period_data[0].columns["q"], wells(0, nwells)["q"] / 2)

# Until it's written, a lazy model depends on the files it was loaded from:
#
# * Don't change or delete them. Using values from a file that has changed since
#   raises an error.
# * Writing to the same directory never replaces a file that's still needed. If
#   `k` depends on its own file, as above, its new values go to a new file beside
#   it, with a warning.

# ### What reads everything
#
# These hold a whole array or list in memory:
#
# * `np.asarray(npf.k)`, `npf.k.compute()` and plotting a whole array
# * editing a lazy list in place, like `rows[0].q = 0.0`
# * a list's column, like `rows.columns["q"]`
# * a list package's `to_dataframe()` or `to_xarray()`
#
# To look at part of an array, select it first, as above.

# ### Running
#
# The files are the same as for a model made from numpy arrays.

loaded.run()
