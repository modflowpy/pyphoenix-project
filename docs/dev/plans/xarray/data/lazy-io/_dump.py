"""Building a model from an iMOD Python dump with the benchmarks' builder.

The scripts here run from a worktree with the benchmark harness
(`benchmarks/local/imod_dump.py`), such as `bench-check`, and take the dump's
directory (holding ``imported_simulation.toml``) as an argument.
"""

import sys
import warnings
from pathlib import Path

sys.path.insert(0, "benchmarks/local")
warnings.simplefilter("ignore")


def build(dump, ws, form="grid", backend="dask", subset=1.0):
    """The simulation from the dump in `dump`, in workspace `ws`."""
    import imod_dump

    return imod_dump.build(Path(dump), Path(ws), form, backend, float(subset))


def dump_dir(dump) -> Path:
    """The dump's flow model directory: where its packages' stores are."""
    import tomllib

    dump = Path(dump)
    with open(dump / "imported_simulation.toml", "rb") as f:
        sim = tomllib.load(f)
    ((_, model_toml),) = sim["GroundwaterFlowModel"].items()
    return (dump / model_toml).parent
