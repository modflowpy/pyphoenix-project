"""Which flopy4 code reads a Zarr variable while writing a model's list form.

    pixi run -e dev python <this dir>/list_write_reads.py DUMP SUBSET OUT [VARIABLE]

Run from the bench-check worktree. VARIABLE is a variable name in the dump's
stores (default stage). Prints each distinct flopy4 call stack, innermost
four frames, that read it, with how many reads.
"""

import sys
import traceback
from collections import Counter
from pathlib import Path

import zarr.core.array as za

sys.path.insert(0, str(Path(__file__).parent))
WHO: Counter = Counter()
ON = [False]
VARIABLE = sys.argv[4] if len(sys.argv) > 4 else "stage"
_orig = za.Array.__getitem__


def _counting(self, sel):
    if ON[0] and self.path == VARIABLE:
        stack = [
            f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}:{f.name}"
            for f in traceback.extract_stack()
            if "flopy4" in f.filename
        ]
        WHO[" < ".join(reversed(stack[-4:]))] += 1
    return _orig(self, sel)


za.Array.__getitem__ = _counting
import dask  # noqa: E402
from _dump import build  # noqa: E402

from flopy4.mf6.write_context import WriteContext  # noqa: E402

dask.config.set(scheduler="synchronous")
sim = build(sys.argv[1], sys.argv[3], "list", "dask", sys.argv[2])
ON[0] = True
sim.write(context=WriteContext(array_format="binary", list_format="binary"))
for k, v in WHO.most_common():
    print(v, k)
