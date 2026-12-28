"""A VertexGrid's coordinates and flopy3-style reads, saved to compare before and after."""
import pickle, sys, warnings
import numpy as np
from flopy4.mf6.utils.grid import VertexGrid
warnings.simplefilter("ignore")
V = [[0, 0, 0], [1, 0, 1], [2, 1, 1], [3, 1, 0], [4, 2, 1], [5, 2, 0]]
C2 = [[0, 0.5, 0.5, 4, 0, 1, 2, 3], [1, 1.5, 0.5, 4, 3, 2, 4, 5]]
def A(f):
    try: r = f()
    except Exception as e: return f"{type(e).__name__}: {e}"[:120]
    if r is None: return None
    try: return (type(r).__name__, np.asarray(r, dtype=float))
    except Exception: return (type(r).__name__, repr(r))
out = {}
for name, kw in {"plain": {}, "placed": dict(xoff=100.0, yoff=50.0, angrot=30.0), "no elevations": "none", "cell1d": "1d", "dims only": "dims"}.items():
    z = dict(top=np.zeros(2), botm=-np.arange(1., 7).reshape(3, 2), idomain=np.ones((3, 2), int))
    base = dict(nlay=3, ncpl=2, vertices=V, cell2d=C2)
    if kw == "none": z, kw = {}, {}
    if kw == "1d": base, z, kw = dict(nlay=1, ncpl=2, vertices=V, cell1d=[[0, .5, .5, 2, 0, 1], [1, 1.5, .5, 2, 2, 3]]), {}, {}
    if kw == "dims": base, z, kw = dict(nlay=3, ncpl=2), {}, {}
    try: g = VertexGrid(**base, **z, **kw)
    except Exception as e: out[name] = f"{type(e).__name__}: {e}"[:120]; continue
    o = {k: A(lambda: g.dataset[k].values) for k in ("x", "y", "z", "z_top", "z_bot")}
    for k in ("xcellcenters", "ycellcenters", "zcellcenters", "xvertices", "yvertices", "zvertices", "extent"): o[k] = A(lambda: getattr(g, k))
    g.legacy = True
    for k in ("xcellcenters", "zcellcenters", "zvertices"): o["legacy " + k] = A(lambda: getattr(g, k))
    out[name] = o
if sys.argv[1] == "save": pickle.dump(out, open(sys.argv[2], "wb"))
else:
    old = pickle.load(open(sys.argv[2], "rb")); n = 0
    for c in out:
        if isinstance(out[c], str) or isinstance(old[c], str): print(c, "|", old[c] if isinstance(old[c], str) else "ok", "->", out[c] if isinstance(out[c], str) else "ok"); continue
        for k in out[c]:
            a, b = old[c][k], out[c][k]; n += 1
            same = a == b if not (isinstance(a, tuple) and isinstance(b, tuple)) else a[0] == b[0] and np.allclose(a[1], b[1], rtol=0, atol=1e-12) if isinstance(a[1], np.ndarray) else str(a) == str(b)
            if not same: print("DIFF", c, k, a, "->", b)
    print("compared", n)
