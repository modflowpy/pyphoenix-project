"""Print the dask graph layers and task counts of what the grid write computes.

    pixi run -e dev python <this dir>/graph_layers.py DUMP SUBSET OUT

Run from the bench-check worktree, with a model from an iMOD Python dump. Prints a summary of every band computed:
its array's shape and chunks, its graph's layers (name prefix: tasks) and
its task count after culling.
"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import dask  # noqa: E402
from _dump import build  # noqa: E402

from flopy4.mf6 import lazy  # noqa: E402
from flopy4.mf6.write_context import WriteContext  # noqa: E402

SEEN = Counter()
TASKS = Counter()
_orig = lazy.Bands._read


def _read(self, start, stop):
    if self._lazy:
        part = self._data[start:stop] if self._data.ndim else self._data
        (opt,) = dask.optimize(part)
        prefixes = Counter()
        for k, layer in part.__dask_graph__().layers.items():
            prefixes[k.rsplit("-", 1)[0]] += len(layer)
        sig = (self._data.shape, tuple(prefixes))
        n = len(opt.__dask_graph__())
        TASKS[sig] += n
        if not SEEN[sig]:
            print(self._data.shape, len(self._data.chunks[0]), "chunks;", n, "tasks;", dict(prefixes))
        SEEN[sig] += 1
    return _orig(self, start, stop)


lazy.Bands._read = _read
sim = build(sys.argv[1], sys.argv[3], "grid", "dask", sys.argv[2])
sim.write(context=WriteContext(array_format="binary", list_format="binary"))
print("bands and tasks by kind:")
for sig, n in SEEN.most_common():
    print(f"  {n:5d} bands {TASKS[sig]:6d} tasks  {sig[0]} {sig[1]}")
