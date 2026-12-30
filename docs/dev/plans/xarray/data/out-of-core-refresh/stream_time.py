"""Time and peak of writing 5M values: numpy and dask, text and binary."""
import sys, time, tracemalloc
from pathlib import Path
import dask.array as da, numpy as np, xarray as xr
from flopy4.mf6.codec.writer import dump
from flopy4.mf6.external import write_external_arrays
from flopy4.mf6.write_context import WriteContext
ws = Path(sys.argv[1]); s = (10, 500, 1000); raw = np.random.default_rng(0).random(s)
for name, data, dims in [("numpy", raw, ("nlay", "nrow", "ncol")), ("numpy flat", raw.ravel(), ("nodes",)), ("dask", da.from_array(raw, chunks=(1, 500, 1000)), ("nlay", "nrow", "ncol"))]:
    for fmt in ("internal", "open/close", "binary"):
        c = WriteContext(array_format=fmt)
        def write():
            d = write_external_arrays({"griddata": {"k": xr.DataArray(data, dims=dims)}}, ws, Path("m.npf"), "npf", c)
            with (ws / "m.npf").open("w") as f: dump(d, f, c)
        ts = []
        for _ in range(3): t = time.perf_counter(); write(); ts.append(time.perf_counter() - t)
        tracemalloc.start(); write(); p = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
        print(f"{name:<11}{fmt:<11}{min(ts):6.2f} s  peak {p/1e6:7.1f} MB")
