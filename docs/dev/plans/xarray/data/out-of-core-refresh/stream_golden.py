"""Write every array form, numpy and dask, and pickle the bytes, to compare
two versions of the writer: `stream_golden.py <out.pkl> [other.pkl]`."""
import itertools, pickle, sys, tempfile
from pathlib import Path
import dask.array as da, numpy as np, xarray as xr
from flopy4.mf6.codec.writer import dump, dumps
from flopy4.mf6.external import _write_binary_file, _write_file, write_external_arrays
from flopy4.mf6.write_context import WriteContext

rng = np.random.default_rng(0)
tmp = Path(tempfile.mkdtemp())
shapes = {
    "0d": ((), ()), "1d": ((7,), ("n",)), "long": ((150_000,), ("n",)),
    "grid2d": ((3, 4), ("nrow", "ncol")), "col": ((3, 1), ("nrow", "ncol")),
    "layered1d": ((5, 6), ("nlay", "ncpl")), "wide": ((2, 70_000), ("nlay", "ncpl")),
    "3d": ((5, 3, 4), ("nlay", "nrow", "ncol")), "tall": ((2, 900, 90), ("nlay", "nrow", "ncol")),
    "unit": ((2, 3, 1), ("nlay", "nrow", "ncol")),
}
chunkings = {"numpy": None, "ones": 1, "two": 2, "whole": -1}
attrs = {
    "plain": {}, "iprn": {"iprn": 3, "layer_iprn": {1: 5}}, "flat": {"layered": False},
    "layered": {"layered": True}, "internal": {"format": "internal"},
    "mixed": {"layer_open_close": {1: "a.txt"}, "layer_open_close_binary": {1: True}},
    "file": {"open_close": "a b.txt", "open_close_binary": True}, "netcdf": {"netcdf": True},
}
values = {
    "float": lambda s: rng.random(s), "int": lambda s: rng.integers(0, 99, s),
    "const": lambda s: np.full(s, 2.5),
    "layerconst": lambda s: np.broadcast_to(np.arange(s[0]).reshape(-1, *[1] * (len(s) - 1)), s) * 1.5 if s else np.array(1.5),
}
out = {}
def run(key, f):
    try: out[key] = f()
    except Exception as e: out[key] = f"{type(e).__name__}: {e}"
def files(da_, ctx):
    ws = Path(tempfile.mkdtemp(dir=tmp))
    text = dumps(write_external_arrays({"griddata": {"k": da_}}, ws, Path("m.npf"), "npf", ctx), ctx)
    return text, {p.name: p.read_bytes() for p in sorted(ws.iterdir())}
def dumpf(d, ctx):
    p = tmp / "f"
    with p.open("w") as f: dump(d, f, ctx)
    return p.read_bytes()
for (sn, (s, dims)), (vn, make) in itertools.product(shapes.items(), values.items()):
    raw = make(s)
    for cn, c in chunkings.items():
        if sn in ("long", "wide", "tall") and c in (1, 2): c = 40_000 if sn != "tall" else 60
        data = raw if c is None else da.from_array(np.asarray(raw), chunks=c if s else -1)
        for an, a in attrs.items():
            v = xr.DataArray(data, dims=dims, attrs=a)
            for prec in (None, 3):
                ctx = WriteContext(float_precision=prec, use_netcdf=an == "netcdf") if prec else WriteContext(use_netcdf=an == "netcdf")
                d = {"griddata": {"a": 1, "k": v, "z": v}, "period 1": {"": v}}
                k = (sn, vn, cn, an, prec)
                run((*k, "dumps"), lambda: dumps(d, ctx)); run((*k, "dump"), lambda: dumpf(d, ctx))
        for fmt in ("open/close", "binary"):
            run((sn, vn, cn, fmt), lambda: files(xr.DataArray(data, dims=dims), WriteContext(array_format=fmt)))
pickle.dump(out, open(sys.argv[1], "wb"))
print(len(out), "cases,", sum(isinstance(v, str) and "Error: " in v[:40] for v in out.values()), "raise")
if len(sys.argv) > 2:
    old = pickle.load(open(sys.argv[2], "rb"))
    bad = [k for k in old if old[k] != out[k]]
    print(len(bad), "differ"); [print(k, repr(old[k])[:300], "\n   ", repr(out[k])[:300]) for k in bad[:8]]
