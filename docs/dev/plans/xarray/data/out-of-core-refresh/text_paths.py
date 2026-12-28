"""Text writing time by path: text_paths.py [nopyarrow]. Prints a digest too."""
import hashlib, sys, time
import numpy as np
from flopy4.mf6.codec.writer.filters import array2text, data2lines
from flopy4.mf6.gwf import Wel
from flopy4.mf6.item_table import ItemTable, Rows
if "nopyarrow" in sys.argv:
    from flopy4.mf6 import number_text; number_text.pa = None
rng = np.random.default_rng(0); f = rng.random((10, 500, 1000)); i = rng.integers(0, 50, f.shape)
def rows(n):
    r = Rows(); r.append(ItemTable(Wel.StressPeriodData, {"cellid": rng.integers(0, 100, (n, 3)), "q": rng.random(n)}, n)); return r
big, small, tiny = rows(800_000), [rows(50) for _ in range(5000)], [rows(200) for _ in range(2000)]
cases = {"floats": lambda: array2text(f), "ints": lambda: array2text(i), "precision 6": lambda: array2text(f[:4], 6), "whole floats": lambda: array2text(np.floor(f * 50)),
  "800k rows": lambda: data2lines(big), "5000 x 50 rows": lambda: (s for r in small for s in data2lines(r)), "2000 x 200 rows": lambda: (s for r in tiny for s in data2lines(r))}
for n, c in cases.items():
    ts = []
    for _ in range(3): t = time.perf_counter(); s = "".join(c()); ts.append(time.perf_counter() - t)
    print(f"{n:<16}{min(ts):6.3f} s  {hashlib.md5(s.encode()).hexdigest()[:8]}")
