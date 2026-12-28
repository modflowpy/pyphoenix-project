"""Peak of writing text by size: Python's (tracemalloc) and pyarrow's.
text_peak.py <dir>"""
import sys, tracemalloc
from pathlib import Path
import dask.array as da, numpy as np, pyarrow as pa
from flopy4.mf6.codec.writer.filters import array2text, data2lines
from flopy4.mf6.gwf import Wel
from flopy4.mf6.item_table import ItemTable, Rows
ws = Path(sys.argv[1])
def peak(make):
    def write():
        with (ws / "p.txt").open("w") as f: f.writelines(make())
    write(); tracemalloc.start(); write(); p = tracemalloc.get_traced_memory()[1]; tracemalloc.stop(); return p / 1e6
def rows(n):
    r = Rows(); r.append(ItemTable(Wel.StressPeriodData, {"cellid": np.ones((n, 3), int), "q": np.random.rand(n)}, n)); return r
for n in (20_000, 80_000, 320_000, 1_280_000):
    r = rows(n); print("rows", n, f"{peak(lambda: data2lines(r)):.1f} MB")
for nlay in (2, 8, 32, 128):
    d = da.random.random((nlay, 300, 300), chunks=(1, 300, 300)); a = np.random.rand(nlay, 300, 300)
    print("layers", nlay, f"dask {peak(lambda: array2text(d)):.1f}  numpy {peak(lambda: array2text(a)):.1f} MB")
print("pyarrow pool peak", pa.default_memory_pool().max_memory() / 1e6, "MB")
