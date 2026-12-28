# # Large models
#
# When a model's input data exceeds available RAM, you can pass FloPy 4 lazy
# arrays and lists that are read or computed in chunks. FloPy 4 constructs,
# writes, and loads the model without materializing the full arrays or lists
# in memory. This guide demonstrates the workflow using a small runnable model.
#
# Lazy I/O requires the optional dependencies: `pip install flopy4[optional]`.
#
# Note that MODFLOW 6 itself loads the full model into memory at runtime, so
# running a very large model still requires enough RAM on the target machine
# or a model partitioned to run in parallel.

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
# A [Dask](https://docs.dask.org/en/stable/array.html) array is split into
# chunks that are read or computed on demand. Any package field that accepts
# a NumPy array also accepts a Dask array. Peak memory during writing depends
# on chunk size rather than total array size, so chunk by layer (or smaller
# blocks if individual layers are large).
#
# The example below generates arrays synthetically; in practice, they usually
# come from on-disk datasets such as `da.from_zarr` or
# `xarray.open_dataset(..., chunks=...)` for NetCDF.

nlay, nrow, ncol = 5, 40, 50
shape = (nlay, nrow, ncol)
chunks = (1, nrow, ncol)

layer = da.arange(nlay, chunks=1)[:, None, None]
row = da.arange(nrow, chunks=nrow)[None, :, None]
k = (10.0 / (layer + 1) + row / nrow) * da.ones(shape, chunks=chunks)
botm = -10.0 * (layer + 1) * da.ones(shape, chunks=chunks)
k

# Pass uniform arrays as scalars (such as `top=0.0` below). Scalars use
# negligible memory and are written with a `CONSTANT` control record.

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

# Period arrays (such as `Rcha.recharge`) work the same way.

rates = da.random.default_rng(0).random((nper, nrow, ncol), chunks=(1, nrow, ncol)) * 1e-3
rcha = Rcha(parent=gwf, recharge={kper: rates[kper] for kper in range(nper)})

# ### Lazy lists
#
# For list-based input, pass a `LazyTable` instead of an in-memory sequence of
# rows. It takes the package's row class, the total row count, and a callable
# returning a column dictionary for any `[start, stop)` slice. FloPy 4 requests
# up to 10,000 rows at a time and may request the same slice more than once, so
# the callable must be deterministic.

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
# Write large arrays and lists to external binary files (`OPEN/CLOSE ... (BINARY)`).
# Binary files are smaller and faster to write than ASCII files, and can be read
# back selectively in chunks.

with WriteContext(array_format="binary", list_format="binary"):
    sim.write()

sorted(p.name for p in workspace.iterdir())

# Note: grid-array stress packages with multiple stress arrays or auxiliary
# variables are validated during writing to verify that every active cell has
# values in either all arrays or none. This validation requires an extra pass,
# so a lazy stress array is computed twice. If computing an array is expensive,
# persist it first (for example, with `da.to_zarr`) and pass the saved array.

# ### Loading
#
# By default, `Simulation.load()` reads all data eagerly into memory. Passing
# `chunks` keeps external arrays (`OPEN/CLOSE`) lazy so they are read on demand.
# Use `chunks="auto"` for one chunk per layer, or `chunks={"layer": 10}` to
# group 10 layers per chunk.

loaded = Simulation.load(workspace / "mfsim.nam", chunks="auto")
npf = loaded.models[0].npf
npf.k

# Packages store gridded arrays flat (1-D), matching MODFLOW 6. Use
# `to_xarray()` to index by `(layer, row, col)` while staying lazy — the
# selection below reads only the third layer's conductivity and elevations:

third = npf.to_xarray()["k"].isel(layer=2)
assert isinstance(third.data, da.Array)
assert np.array_equal(third, k[2].compute())

# External list files are loaded lazily as well. Slicing a `LazyTable` reads
# only the requested rows.

wel = loaded.models[0].wel[0]
rows = wel.stress_period_data[0]
print(len(rows), rows[:2])
assert rows.lazy

# Lazy loading behavior depends on the external file format:
#
# | Input type | Binary external file | ASCII external file |
# |---|---|---|
# | Array | reads only the requested chunk | reads the full file (use one file per layer) |
# | List | reads only the requested rows | reads only the requested rows if numeric-only |
#
# Data written inline (`INTERNAL` or directly in a package block) are always
# loaded eagerly. External lists containing boundnames, time-series names, or
# inline comments, as well as keyword-led period blocks (such as SFR), are also
# loaded eagerly.

# ### Modifying a loaded model
#
# Operations on a lazy Dask array produce another lazy array. To transform a
# lazy list without loading it into memory, wrap it in a new `LazyTable` that
# reads slices from the original table.


def halved(start, stop):
    columns = rows[start:stop].columns
    return {**columns, "q": columns["q"] / 2}


npf.k = npf.k * 2
wel.stress_period_data[0] = LazyTable(Wel.StressPeriodData, len(rows), halved)

# When writing to a new workspace, unchanged external files are copied directly
# without reading or deserializing their contents.

loaded.workspace = workspace / "changed"
loaded.write()

changed = Simulation.load(loaded.workspace / "mfsim.nam", chunks="auto").models[0]
assert np.array_equal(changed.npf.k.compute(), 2 * k.ravel().compute())
assert np.array_equal(changed.wel[0].stress_period_data[0].columns["q"], wells(0, nwells)["q"] / 2)

# Until written, a lazily loaded model still depends on its source external
# files:
#
# * Do not modify or delete those source files; reading from a file that has
#   changed since loading raises an error.
# * Writing back to the same workspace never overwrites a source file that a
#   lazy array or list still reads from. If `k` derives from its own source
#   file (as above), FloPy 4 writes the updated data to a new sibling file and
#   emits a warning.

# ### Operations that trigger full materialization
#
# The following operations load an entire array or list into memory:
#
# * `np.asarray(npf.k)`, `npf.k.compute()`, or plotting an entire array
# * Modifying a lazy list in place (for example, `rows[0].q = 0.0`)
# * Accessing a full column from a lazy list (for example, `rows.columns["q"]`)
# * Calling `to_dataframe()` or `to_xarray()` on a list-based package
#
# To inspect a subset of a large array, slice it first via `to_xarray().isel(...)`.

# ### Running
#
# The written input files are identical to those produced from in-memory NumPy
# arrays and can be run directly with MODFLOW 6.

loaded.run()
