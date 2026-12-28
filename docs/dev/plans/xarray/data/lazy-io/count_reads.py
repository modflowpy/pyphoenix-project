"""Zarr reads of one grid package's row count against reading its rows.

    pixi run -e dev python <this dir>/count_reads.py DUMP SUBSET OUT [PACKAGE]

Run from the bench-check worktree. PACKAGE is a grid package attribute of the
flow model (riv, drn or ghb; default riv); its first package is used.
"""

import sys
from collections import Counter
from pathlib import Path

import zarr.core.array as za

sys.path.insert(0, str(Path(__file__).parent))
SEL: Counter = Counter()
_orig = za.Array.__getitem__


def _counting(self, sel):
    out = _orig(self, sel)
    SEL[(self.path, repr(sel))] += 1
    return out


za.Array.__getitem__ = _counting


def show(label):
    arrays = Counter()
    for (p, s), n in SEL.items():
        arrays[p] += n
    print(label, dict(arrays), "e.g.", list(SEL)[:2])
    SEL.clear()


def main(dump, subset, out, attr="riv"):
    import dask.array as da
    import numpy as np
    from _dump import build

    from flopy4.mf6.constants import FILL_DNODATA

    sim = build(dump, out, "grid", "dask", subset)
    gwf = next(iter(sim.models))
    pkg = getattr(gwf, attr)[0]
    blocks, _, _ = pkg.period_blocks()
    block = blocks[sorted(blocks)[0]]
    print("block tags", list(block), "chunks", {t: v.chunks[0][:4] for t, v in block.items() if v is not None})
    SEL.clear()
    arrays = [v for v in block.values() if v is not None]
    mask = da.asarray(arrays[0]) != FILL_DNODATA
    mask.map_blocks(lambda b: np.array([b.sum()]), chunks=((1,) * len(mask.chunks[0]),), dtype=int).compute()
    show("count")
    bounds = np.cumsum((0, *mask.chunks[0]))
    for a, b in zip(bounds[:-1], bounds[1:]):
        arrays[0][a:b].compute()
    show("per-chunk slices")
    arrays[0].compute()
    show("whole")


main(*sys.argv[1:])
