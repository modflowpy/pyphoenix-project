"""
Re-write MODFLOW 6 test simulations with flopy4 and compare the re-run's
output with the original run's.

The simulations come from MODFLOW 6's autotest run with the mf6_keep
plugin (`--mf6-keep`), which keeps each test's workspace, input and
output. Each simulation is copied without its output, loaded and written
by flopy4 (as text or with NetCDF input), run, and each output file its
input names is compared.
"""

import filecmp
import os
import re
import shutil
import struct
import subprocess
import sys
import warnings
from pathlib import Path

import numpy as np

from . import mf6_input
from .mf6_keep import original_name

VARIANTS = ("ascii", "structured", "layered")

# workspaces MODFLOW 6's autotest runs comparison programs in
COMPARISON_DIRS = {
    "mf2005",
    "mfnwt",
    "mfusg",
    "mflgr",
    "libmf6",
    "mf6",
    "mf6_regression",
}

NORMAL_TERMINATION = "normal termination of simulation"
COMMENT = re.compile(r"\s*(#|!|//)")
FILE_KEYWORDS = {"FILEIN", "FILEOUT", "OPEN/CLOSE"}


def find_simulations(kept: Path) -> list[Path]:
    """Simulation workspaces in a kept test workspace, relative to it,
    without comparison programs' workspaces."""
    sims = []
    for nam in sorted(kept.rglob("mfsim.nam")):
        rel = nam.parent.relative_to(kept)
        if rel.parts and rel.parts[0] in COMPARISON_DIRS:
            continue
        sims.append(rel)
    return sims


def _is_text(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return b"\0" not in f.read(4096)
    except OSError:
        return False


def _tokens(line: str) -> list[str]:
    if COMMENT.match(line):
        return []
    return [t.strip("\"'") for t in line.split()]


def _sim_files(sim_ws: Path):
    """Files in a simulation workspace and its subdirectories, without
    other simulations' or comparison programs' workspaces."""
    for path in sim_ws.iterdir():
        if path.is_file():
            yield path
        elif (
            path.is_dir() and path.name not in COMPARISON_DIRS and not (path / "mfsim.nam").exists()
        ):
            yield from _sim_files(path)


def _original_prefix(kept: Path) -> re.Pattern:
    """Absolute paths into the test's original workspace, which was copied
    to `kept` (e.g. a flopy-written FMI file's flow budget path)."""
    name = re.escape(original_name(kept))
    # from the start of a path: of a token, or after a quote or =
    start = r"(?<![^\s\"'=])"
    return re.compile(start + r"(?:[A-Za-z]:)?[/\\][^\s\"']*?[/\\]" + name + r"(?=[/\\])")


def rebase_paths(root: Path, kept: Path):
    """Point absolute paths into the test's original workspace, in the text
    files of a copy at `root`, into the copy."""
    prefix = _original_prefix(kept)
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix == ".lst" or not _is_text(path):
            continue
        text = path.read_text(errors="replace")
        new = prefix.sub(lambda m: str(root), text)
        if new != text:
            path.write_text(new)


def file_records(
    sim_ws: Path, kept: Path | None = None
) -> tuple[list[tuple[str, Path]], set[Path]]:
    """
    Files a simulation's input names: (keyword, path) of each output, the
    keyword before FILEOUT (e.g. HEAD, BUDGET, CONTINUOUS), and the paths of
    files it reads (FILEIN, OPEN/CLOSE). Paths are resolved from the
    simulation workspace, and absolute paths into the test's original
    workspace into `kept`. Every text file in the workspace is scanned.
    """
    prefix = _original_prefix(kept) if kept else None
    outputs, inputs = [], set()
    for path in _sim_files(sim_ws):
        if not _is_text(path) or path.suffix == ".lst":
            continue
        with path.open(errors="replace") as f:
            for line in f:
                toks = _tokens(line)
                for i, tok in enumerate(toks[:-1]):
                    key = tok.upper()
                    if key not in FILE_KEYWORDS:
                        continue
                    name = toks[i + 1]
                    if prefix is not None:
                        name = prefix.sub(lambda m: str(kept), name)
                    target = (sim_ws / name).resolve()
                    if key == "FILEOUT":
                        outputs.append((toks[i - 1].upper() if i else "", target))
                    else:
                        inputs.add(target)
    # a file one simulation writes and another reads (e.g. an FMI
    # package's flow model budget) stays input
    unique = {p: k for k, p in reversed(outputs) if p not in inputs}
    return [(k, p) for p, k in reversed(unique.items())], inputs


def listing_files(sim_ws: Path) -> list[Path]:
    """Simulation listing files: mfsim.lst, or mfsim.p<rank>.lst per
    process of a parallel run."""
    return sorted(sim_ws.glob("mfsim.p*.lst")) or [p for p in [sim_ws / "mfsim.lst"] if p.is_file()]


def validate_mode(sim_ws: Path) -> bool:
    """Whether a simulation was run in validate mode, which writes no
    results."""
    return any("--mode=validate" in p.read_text(errors="replace") for p in listing_files(sim_ws))


def terminated_normally(sim_ws: Path) -> bool:
    lsts = listing_files(sim_ws)
    return bool(lsts) and all(
        NORMAL_TERMINATION in p.read_text(errors="replace").lower() for p in lsts
    )


def dev_options(sim_ws: Path) -> set[str]:
    """DEV_ options a simulation's input gives (option keywords in OPTIONS
    blocks, where MODFLOW 6 defines them); flopy4 doesn't write them."""
    found = set()
    for path in _sim_files(sim_ws):
        if _is_text(path) and path.suffix != ".lst":
            in_options = False
            with path.open(errors="replace") as f:
                for line in f:
                    words = [t.upper() for t in _tokens(line)]
                    if words[:2] == ["BEGIN", "OPTIONS"]:
                        in_options = True
                    elif words[:1] == ["END"]:
                        in_options = False
                    elif in_options and words and words[0].startswith("DEV_"):
                        found.add(words[0])
    return found


def ncpus(sim_ws: Path) -> int:
    """Processes a simulation ran with, from its listing files."""
    return len(list(sim_ws.glob("mfsim.p*.lst"))) or 1


def grid_types(sim_ws: Path) -> set[str]:
    """Discretization types (DIS6, DISV6, DISU6, ...) of the simulation's
    models."""
    types = set()
    for toks in map(_tokens, (sim_ws / "mfsim.nam").read_text().splitlines()):
        if (
            len(toks) > 1
            and toks[0].upper().endswith("6")
            and toks[0][:2].upper()
            in (
                "GW",
                "PR",
                "CH",
                "OL",
                "SW",
            )
        ):
            namefile = sim_ws / toks[1]
            if not namefile.is_file():
                continue
            for mtoks in map(_tokens, namefile.read_text().splitlines()):
                if mtoks and mtoks[0].upper().startswith("DIS"):
                    types.add(mtoks[0].upper())
    return types


def variant_skip_reason(sim_ws: Path, variant: str) -> str | None:
    grids = grid_types(sim_ws)
    if variant == "structured" and grids - {"DIS6"}:
        return f"structured NetCDF input needs DIS grids, not {sorted(grids)}"
    if variant == "layered" and grids - {"DIS6", "DISV6"}:
        return f"layered NetCDF input needs DIS or DISV grids, not {sorted(grids)}"
    return None


def copy_without_output(src: Path, dst: Path, outputs: set[Path]):
    """Copy a kept test workspace, without comparison programs' workspaces,
    listing files, or the outputs its simulations name."""
    src = src.resolve()

    def ignore(dirpath, names):
        here = Path(dirpath).resolve()
        ignored = set()
        for n in names:
            p = here / n
            if (here == src and n in COMPARISON_DIRS) or (
                p.is_file() and (p in outputs or p.suffix == ".lst")
            ):
                ignored.add(n)
        return ignored

    shutil.copytree(src, dst, ignore=ignore, dirs_exist_ok=True)


def rewrite(sim_ws: Path, variant: str):
    """Load the simulation in `sim_ws` with flopy4 and write it in place."""
    from flopy4.mf6 import NetCDFFormat, Simulation

    sim = Simulation.load(sim_ws / "mfsim.nam")
    if variant == "ascii":
        sim.write()
        return

    from flopy4.mf6.netcdf import NetCDFModel
    from flopy4.mf6.write_context import WriteContext

    fmt = NetCDFFormat(variant)
    for model in sim.models:
        nc_name = f"{model.name}.input.nc"
        model.netcdf_input_file = Path(nc_name)
        NetCDFModel.from_model(model, netcdf_format=fmt).to_netcdf(sim_ws / nc_name)
    with WriteContext(use_netcdf=True):
        sim.write()


def run(
    sim_ws: Path,
    mf6: str,
    nprocs: int = 1,
    mpiexec: str | None = None,
    timeout: float = 600.0,
    args: tuple[str, ...] = (),
):
    if nprocs > 1:
        # as MODFLOW 6's autotest: Intel MPI (Windows) has no --oversubscribe
        over = [] if sys.platform == "win32" else ["--oversubscribe"]
        cmd = [mpiexec, *over, "-np", str(nprocs), mf6, "-p", *args]
    else:
        cmd = [mf6, *args]
    return subprocess.run(cmd, cwd=sim_ws, capture_output=True, text=True, timeout=timeout)


# tolerances, as MODFLOW 6's autotest sets them from the solver's


def _ims_value(sim_ws: Path, *names: str) -> float | None:
    """The largest (loosest) of a setting's values over a simulation's
    solution files, by any of its `names`."""
    value = None
    for pth in [*sim_ws.glob("*.ims"), *sim_ws.glob("*.ims6")]:
        for toks in map(_tokens, pth.read_text(errors="replace").splitlines()):
            if len(toks) > 1 and toks[0].lower() in names:
                v = float(toks[1].lower().replace("d", "e"))  # Fortran 1.0d-6
                value = v if value is None else max(value, v)
    return value


def htol(sim_ws: Path, default: float = 0.001) -> float:
    dvclose = _ims_value(sim_ws, "outer_dvclose", "outer_hclose")
    return max(default, 5.0 * dvclose) if dvclose is not None else default


def rclose(sim_ws: Path) -> float:
    value = _ims_value(sim_ws, "inner_rclose")
    return 0.5 if value is None else 5.0 * value


# comparisons


# a dependent-variable record's header: kstp, kper, pertim, totim, text,
# ncol, nrow, ilay, by the size of its reals
DV_HEADER = {8: "<2i2d16s3i", 4: "<2i2f16s3i"}


def _dv_format(path: Path) -> tuple[str, int] | None:
    """(text, real size) of the first record in a binary dependent-variable
    file (e.g. HEAD, CONCENTRATION, STAGE), or None if it isn't one."""
    with path.open("rb") as f:
        head = f.read(48)
    for size, fmt in ((8, "<2i2d16s"), (4, "<2i2f16s")):
        n = struct.calcsize(fmt)
        if len(head) < n:
            continue
        kstp, kper, _, _, text = struct.unpack(fmt, head[:n])
        try:
            text = text.decode("ascii").strip()
        except UnicodeDecodeError:
            continue
        if kstp >= 0 and kper >= 0 and text and text.replace("-", "").replace(" ", "").isalnum():
            return text, size
    return None


def _dv_records(path: Path, size: int) -> list[tuple[tuple, np.ndarray]]:
    """Every record of a dependent-variable file, in order: (header:
    kstp, kper, totim, text, ilay, ncol, nrow; values)."""
    fmt = DV_HEADER[size]
    n, dtype = struct.calcsize(fmt), np.dtype("<f8" if size == 8 else "<f4")
    data, pos, records = path.read_bytes(), 0, []
    while pos < len(data):
        if pos + n > len(data):
            raise ValueError(f"truncated record header at byte {pos}")
        kstp, kper, _, totim, text, ncol, nrow, ilay = struct.unpack_from(fmt, data, pos)
        pos += n
        count = ncol * nrow
        if ncol < 0 or nrow < 0 or pos + count * size > len(data):
            raise ValueError(f"truncated record at byte {pos}")
        values = np.frombuffer(data, dtype, count, pos).astype(float)
        pos += count * size
        header = (kstp, kper, totim, text.decode("ascii").strip(), ilay, ncol, nrow)
        records.append((header, values))
    return records


def compare_binary_dv(orig: Path, new: Path, tol: float, outfile: Path) -> bool:
    """Compare two dependent-variable files (HEAD, CONCENTRATION, STAGE,
    ...) record by record, read by position: the same records (time step,
    period, time, text, layer, shape) in the same order, and each value to
    `tol`. Not flopy's compare_heads, which skips a file whose name lacks
    hds/hed/ucn and compares only the times both files have, nor its
    HeadFile, which keys records by time (two steps at one time, e.g. zero-
    length steady-state periods, overwrite each other). A file that isn't
    one is compared byte for byte."""
    fmt = _dv_format(orig)
    if fmt is None:
        return filecmp.cmp(orig, new, shallow=False)
    problems = []
    try:
        a, b = _dv_records(orig, fmt[1]), _dv_records(new, fmt[1])
        ha, hb = [h for h, _ in a], [h for h, _ in b]
        if ha != hb:
            first = next(
                (i for i, (x, y) in enumerate(zip(ha, hb)) if x != y), min(len(ha), len(hb))
            )
            problems.append(f"records differ: {len(ha)} vs {len(hb)}, first at record {first + 1}")
        else:
            for (h, x), (_, y) in zip(a, b):
                bad = ~np.isclose(x, y, rtol=0.0, atol=tol, equal_nan=True)
                if bad.any():
                    i = int(np.flatnonzero(bad)[0])
                    problems.append(
                        f"{h[3]} kstp {h[0]} kper {h[1]} layer {h[4]}: {bad.sum()} differ, "
                        f"first at {i}: {x[i]:.6g} vs {y[i]:.6g} (tol {tol:g})"
                    )
                    if len(problems) >= 20:
                        problems.append("...")
                        break
    except Exception as e:
        if filecmp.cmp(orig, new, shallow=False):
            return True
        problems = [f"not read as {fmt[0]} records ({type(e).__name__}: {e}); bytes differ"]
    if problems:
        outfile.write_text("\n".join(problems) + "\n")
    return not problems


def compare_budget(orig: Path, new: Path, tol: float, outfile: Path) -> bool:
    from flopy.utils.compare import compare_cell_budget

    if orig.stat().st_size == 0 and new.stat().st_size == 0:
        return True
    try:
        ok = compare_cell_budget(orig, new, outfile=outfile, rclose=tol)
        problems = strict_budget_diffs(orig, new, tol)
    except Exception:
        return filecmp.cmp(orig, new, shallow=False)
    if problems:
        with outfile.open("a") as f:
            f.write("strict comparison:\n" + "\n".join(problems) + "\n")
    return ok and not problems


def _budget_records(path: Path) -> dict[tuple, np.ndarray]:
    """Each record of a cell budget file by (kstp, kper, text, model,
    package, model 2, package 2, occurrence)."""
    from flopy.utils import CellBudgetFile

    cbc = CellBudgetFile(path, precision="double")
    records, seen = {}, {}
    for i, rec in enumerate(cbc.recordarray):
        key = (
            int(rec["kstp"]),
            int(rec["kper"]),
            *(
                rec[f].decode().strip() if isinstance(rec[f], bytes) else str(rec[f]).strip()
                for f in ("text", "modelnam", "paknam", "modelnam2", "paknam2")
            ),
        )
        n = seen[key] = seen.get(key, -1) + 1
        records[(*key, n)] = cbc.get_record(i)
    return records


def strict_budget_diffs(orig: Path, new: Path, tol: float, limit: int = 20) -> list[str]:
    """Differences between two cell budget files that flopy's
    `compare_cell_budget` misses: a record in one file only, a different
    number of entries or cells, and values that differ where either file
    (not both) exceeds the tolerance, e.g. a flow present in one file and
    zero in the other. Every record of a text is compared (not only the
    first), with every field of list records (node numbers exactly).
    A value differs by more than the tolerance plus a relative 1e-6 (input
    re-written with fewer digits shifts large flows a little)."""
    vmin = max(tol, 1e-6)
    atol = 5.0 * vmin
    rtol = 1e-6
    a, b = _budget_records(orig), _budget_records(new)
    problems = [f"only in original: {k}" for k in a if k not in b]
    problems += [f"only in re-run: {k}" for k in b if k not in a]
    for key in (k for k in a if k in b):
        v0, v1 = a[key], b[key]
        fields = v0.dtype.names or (None,)
        if (v1.dtype.names or (None,)) != fields or v0.size != v1.size:
            problems.append(f"{key}: entries or fields differ ({v0.size} vs {v1.size})")
            continue
        for name in fields:
            x = np.ravel(v0 if name is None else v0[name]).astype(float)
            y = np.ravel(v1 if name is None else v1[name]).astype(float)
            if name in ("node", "node2"):
                bad = x != y
            else:
                big = (np.abs(x) > vmin) | (np.abs(y) > vmin)
                bad = big & (np.abs(x - y) > atol + rtol * np.maximum(np.abs(x), np.abs(y)))
            if bad.any():
                i = int(np.argmax(bad))
                problems.append(
                    f"{key}{'' if name is None else ' ' + name}: {int(bad.sum())} differ, "
                    f"first at entry {i + 1}: {x[i]:.6g} vs {y[i]:.6g} (tol {atol:.3g})"
                )
        if len(problems) >= limit:
            problems.append("...")
            break
    return problems


def compare_csv(orig: Path, new: Path, tol: float, outfile: Path) -> bool:
    def read(p):
        lines = p.read_text(errors="replace").splitlines()
        return lines[0] if lines else "", [ln.split(",") for ln in lines[1:]]

    h0, r0 = read(orig)
    h1, r1 = read(new)
    if h0.strip().lower() != h1.strip().lower() or len(r0) != len(r1):
        outfile.write_text(f"header or row count differs\n{h0}\n{h1}\n")
        return False
    for i, (a, b) in enumerate(zip(r0, r1)):
        if len(a) != len(b):
            outfile.write_text(f"row {i + 1}: column count differs\n")
            return False
        for x, y in zip(a, b):
            try:
                fx, fy = float(x), float(y)
            except ValueError:
                if x.strip().lower() != y.strip().lower():
                    outfile.write_text(f"row {i + 1}: {x!r} != {y!r}\n")
                    return False
                continue
            if not np.isclose(fx, fy, rtol=1e-5, atol=tol):
                outfile.write_text(f"row {i + 1}: {fx} != {fy}\n")
                return False
    return True


def compare_netcdf(orig: Path, new: Path, tol: float, outfile: Path) -> bool:
    """Compare a NetCDF output file's variables value by value: those
    with a time dimension (dependent variables) to `tol`, the others
    (grid, exported input arrays) to a relative 1e-6. Attributes aren't
    compared: the global ones record when the file was written."""
    from netCDF4 import Dataset

    problems = []
    with Dataset(orig) as a, Dataset(new) as b:
        a.set_auto_mask(False)
        b.set_auto_mask(False)
        for name in sorted(set(a.variables) ^ set(b.variables)):
            where = "original" if name in a.variables else "re-run"
            problems.append(f"{name}: only in the {where}")
        for name in sorted(set(a.variables) & set(b.variables)):
            x, y = a[name][...], b[name][...]
            if x.shape != y.shape:
                problems.append(f"{name}: shape {x.shape} vs {y.shape}")
            elif x.dtype.kind in "fiu":
                timed = "time" in a[name].dimensions
                atol, rtol = (tol, 1e-5) if timed else (0.0, 1e-6)
                x, y = np.asarray(x, float), np.asarray(y, float)
                bad = ~np.isclose(x, y, rtol=rtol, atol=atol, equal_nan=True)
                if bad.any():
                    i = tuple(int(j) for j in np.unravel_index(np.flatnonzero(bad)[0], x.shape))
                    problems.append(
                        f"{name}: {bad.sum()} differ, first at {i}: {x[i]:.6g} vs "
                        f"{y[i]:.6g} (atol {atol:g}, rtol {rtol:g})"
                    )
            elif not np.array_equal(x, y):
                problems.append(f"{name}: values differ")
    if problems:
        outfile.write_text("\n".join(problems) + "\n")
    return not problems


def model_listings(sim_ws: Path) -> dict[str, Path]:
    """Each model's listing file, by model name: the name file's LIST
    option, or the name file with the extension .lst."""
    result = {}
    for _, namefile, mname in mf6_input.models(sim_ws):
        lines = mf6_input.read_lines(sim_ws / namefile)
        span = mf6_input.block_span(lines, "OPTIONS")
        name = Path(namefile).with_suffix(".lst")
        for line in lines[span[0] + 1 : span[1]] if span else []:
            words = mf6_input.tokens(line)
            if len(words) > 1 and words[0].upper() == "LIST":
                name = Path(words[1].strip("'\""))
        result[mname.lower()] = sim_ws / name
    return result


# a model's budget table title; a package's (e.g. LAK-1) has its name instead
BUDGET_KEY = re.compile(
    r"^\s*((?:VOLUME|MASS|ENERGY) BUDGET FOR ENTIRE MODEL) AT END OF TIME STEP", re.M
)


def _budget_key(lst: Path) -> str | None:
    """A model listing's budget table title (VOLUME for flow, MASS for
    transport and particles, ENERGY for heat), or None if it prints none."""
    m = BUDGET_KEY.search(lst.read_text(errors="replace"))
    return m.group(1) if m else None


# listing budget entries derived from others, printed with few digits
LIST_DERIVED = {"IN-OUT", "PERCENT_DISCREPANCY"}


def list_budget_diffs(orig: Path, new: Path, tol: float, limit: int = 20) -> list[str]:
    """Differences between two model listing files' budget
    tables (rates and cumulative volumes, each time step printed): budget
    terms, time steps, and each value, to `tol` or a relative 1e-3 (the
    tables print about 5 significant digits)."""
    from flopy.utils import Mf6ListBudget

    key = _budget_key(orig)
    if key is None:
        return []
    a, b = Mf6ListBudget(str(orig), budgetkey=key), Mf6ListBudget(str(new), budgetkey=key)
    if not a.isvalid() or not b.isvalid():
        if a.isvalid() != b.isvalid():
            where = "original" if a.isvalid() else "re-run"
            return [f"budget tables only in the {where}"]
        return [f"{key} tables found but not read by flopy"]
    problems = []
    for kind, x, y in (
        ("rates", a.get_incremental(), b.get_incremental()),
        ("cumulative", a.get_cumulative(), b.get_cumulative()),
    ):
        names = set(x.dtype.names) - {"tslen"}
        other = set(y.dtype.names) - {"tslen"}
        for n in sorted(names ^ other):
            where = "original" if n in names else "re-run"
            problems.append(f"{kind}: {n} only in the {where}")
        if len(x) != len(y):
            problems.append(f"{kind}: {len(x)} vs {len(y)} time steps printed")
            continue
        for n in sorted(names & other):
            u, v = x[n].astype(float), y[n].astype(float)
            if n in LIST_DERIVED:
                bad = ~np.isclose(u, v, rtol=0.0, atol=max(tol, 0.01))
            else:
                bad = ~np.isclose(u, v, rtol=1e-3, atol=tol)
            if bad.any():
                i = np.flatnonzero(bad)[0]
                problems.append(
                    f"{kind} {n}: {bad.sum()} differ, first at kper {x['stress_period'][i] + 1} "
                    f"kstp {x['time_step'][i] + 1}: {u[i]:.6g} vs {v[i]:.6g}"
                )
            if len(problems) >= limit:
                return problems + ["..."]
    return problems


def compare_output(keyword: str, orig: Path, new: Path, sim_ws: Path) -> bool:
    outfile = new.with_name(new.name + ".cmp.out")
    if orig.suffix.lower() == ".nc":
        return compare_netcdf(orig, new, htol(sim_ws), outfile)
    if orig.suffix.lower() == ".csv" or keyword == "BUDGETCSV":
        return compare_csv(orig, new, htol(sim_ws), outfile)
    if keyword == "BUDGET":
        return compare_budget(orig, new, rclose(sim_ws), outfile)
    if _is_text(orig):
        return compare_csv(orig, new, htol(sim_ws), outfile)
    return compare_binary_dv(orig, new, htol(sim_ws), outfile)


def netcdf_input(sim_ws: Path) -> bool:
    """Whether a simulation reads any array input from a NetCDF file."""
    for path in _sim_files(sim_ws):
        if not _is_text(path) or path.suffix == ".lst":
            continue
        with path.open(errors="replace") as f:
            for line in f:
                upper = [t.upper() for t in _tokens(line)]
                if upper[:2] == ["NETCDF", "FILEIN"] or (len(upper) == 2 and upper[1] == "NETCDF"):
                    return True
    return False


def sim_skip_reason(orig_ws: Path) -> str | None:
    """Why a kept simulation isn't re-written, if it isn't."""
    if not terminated_normally(orig_ws):
        return "original run failed (error test)"
    if validate_mode(orig_ws):
        return "original run was in validate mode, which writes no results"
    dev = dev_options(orig_ws)
    if dev:
        return f"DEV_ options flopy4 doesn't write: {', '.join(sorted(dev))}"
    if netcdf_input(orig_ws):
        return "NetCDF input, which flopy4 doesn't load; its ASCII source is covered"
    return None


def prepare(kept: Path, work: Path, records: dict | None = None) -> tuple[list[Path], dict]:
    """Copy a kept test workspace to `work` without its output. Returns its
    simulations and each one's `file_records` (`records`, if given: from
    an earlier copy of the same workspace)."""
    sims = find_simulations(kept)
    if records is None:
        records = {s: file_records(kept / s, kept) for s in sims}
    outputs = {p for outs, _ in records.values() for _, p in outs}
    # an output another simulation reads (e.g. a flow model's budget an
    # FMI package reads) isn't copied either: its writer's re-run writes
    # it, and it's compared; see run_order and restore_shared
    copy_without_output(kept, work, outputs)
    rebase_paths(work, kept)
    return run_order(sims, records), records


def run_order(sims: list[Path], records: dict) -> list[Path]:
    """Simulations in an order that runs a simulation writing a file
    before those reading it (else as found)."""
    writes = {s: {p for _, p in records[s][0]} for s in sims}
    order, left = [], list(sims)
    while left:
        ready = [s for s in left if not any(writes[w] & records[s][1] for w in left if w != s)]
        nxt = ready[0] if ready else left[0]  # a cycle: as found
        order.append(nxt)
        left.remove(nxt)
    return order


def restore_shared(kept: Path, work: Path, sim: Path, records: dict) -> None:
    """Copy the original outputs of a simulation that isn't re-run, or
    whose re-run failed, that other simulations read, into the work copy
    (over any partial file), so its failure isn't also theirs."""
    reads = set().union(*(ins for s, (_, ins) in records.items() if s != sim))
    for _, p in records[sim][0]:
        if p in reads and p.is_file() and p.is_relative_to(kept):
            dst = work / p.relative_to(kept)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)


def _err(e: Exception) -> str:
    msg = str(e).splitlines()[0] if str(e) else ""
    return f"{type(e).__name__}: {msg}"


def run_and_compare(
    kept: Path,
    work: Path,
    sim: Path,
    outputs: list[tuple[str, Path]],
    mf6: str,
    nprocs: int = 1,
    mpiexec: str | None = None,
    timeout: float = 600.0,
    label: str = "re-run",
) -> list[str]:
    """Run the re-written simulation `work / sim` and compare each output
    the kept one wrote. Returns the problems found."""
    new_ws = work / sim
    try:
        proc = run(new_ws, mf6, nprocs, mpiexec, timeout)
    except subprocess.TimeoutExpired:
        return [f"{sim}: {label} timed out"]
    if not terminated_normally(new_ws):
        tail = "\n".join(proc.stdout.splitlines()[-15:])
        return [f"{sim}: {label} failed\n{tail}"]
    problems = []
    for keyword, orig in outputs:
        if not orig.is_file() or not orig.is_relative_to(kept):
            continue  # not written by the original run, or elsewhere
        new = work / orig.relative_to(kept)
        if not new.is_file():
            problems.append(f"{sim}: {label} {keyword} output {new.name} not written")
            continue
        try:
            same = compare_output(keyword, orig, new, kept / sim)
        except Exception as e:
            problems.append(f"{sim}: {label} {keyword} output {new.name} not compared: {_err(e)}")
            continue
        if not same:
            problems.append(
                f"{sim}: {label} {keyword} output {new.name} differs "
                f"(see {os.path.relpath(new, work)}.cmp.out)"
            )
    new_lists = model_listings(new_ws)
    for mname, orig in model_listings(kept / sim).items():
        if not orig.is_file():
            continue
        new = new_lists.get(mname)
        if new is None or not new.is_file():
            problems.append(f"{sim}: {label} listing file of model {mname} not written")
            continue
        try:
            diffs = list_budget_diffs(orig, new, rclose(kept / sim))
        except Exception as e:
            problems.append(
                f"{sim}: {label} listing budget of model {mname} not compared: {_err(e)}"
            )
            continue
        if diffs:
            out = new.with_name(new.name + ".cmp.out")
            out.write_text("\n".join(diffs) + "\n")
            problems.append(
                f"{sim}: {label} listing budget of model {mname} differs "
                f"(see {os.path.relpath(out, work)})"
            )
    return problems


def roundtrip(
    kept: Path,
    work: Path,
    variant: str,
    mf6: str,
    mpiexec: str | None = None,
    timeout: float = 600.0,
) -> list[str]:
    """
    Re-write and re-run each simulation of a kept test workspace in a copy
    at `work`, and compare their output with the original run's. Returns
    the problems found; raises `RoundTripSkip` when nothing can be compared.
    """
    kept = kept.resolve()
    sims, records = prepare(kept, work)
    problems, skipped, ran = [], [], 0
    for sim in sims:
        orig_ws = kept / sim
        if not listing_files(orig_ws):
            # the test didn't run this simulation with mf6
            restore_shared(kept, work, sim, records)
            continue
        reason = sim_skip_reason(orig_ws) or variant_skip_reason(orig_ws, variant)
        nprocs = ncpus(orig_ws)
        if not reason and nprocs > 1 and not mpiexec:
            reason = f"parallel ({nprocs} processes), no --mpiexec"
        if reason:
            skipped.append(f"{sim}: {reason}")
            restore_shared(kept, work, sim, records)
            continue
        try:
            rewrite(work / sim, variant)
        except Exception as e:
            problems.append(f"{sim}: flopy4 re-write failed: {type(e).__name__}: {e}")
            restore_shared(kept, work, sim, records)
            continue
        ran += 1
        try:
            if variant != "ascii" and mf6_input.DFN_PATH is not None:
                _, text, _ = mf6_input.netcdf_keyword_check(work / sim)
                problems += [f"{sim}: flopy4 wrote {t} as text, not NETCDF" for t in text]
            problems += run_and_compare(
                kept, work, sim, records[sim][0], mf6, nprocs, mpiexec, timeout
            )
        except Exception as e:
            problems.append(f"{sim}: comparison failed: {_err(e)}")
        if not terminated_normally(work / sim):
            restore_shared(kept, work, sim, records)
    if not ran and not problems:
        raise RoundTripSkip("; ".join(skipped) or "no simulation run by MODFLOW 6")
    warn_skipped(skipped)
    return problems


def control(
    kept: Path,
    work: Path,
    mf6: str,
    mpiexec: str | None = None,
    timeout: float = 600.0,
) -> list[str]:
    """Re-run each simulation of a kept test workspace in a copy at `work`
    with its input unchanged (no flopy4), and compare its output with the
    original run's: whether MODFLOW 6 reproduces its own run here. Returns
    the problems found."""
    kept = kept.resolve()
    sims, records = prepare(kept, work)
    problems = []
    for sim in sims:
        orig_ws = kept / sim
        nprocs = ncpus(orig_ws)
        if (
            not listing_files(orig_ws)
            or not terminated_normally(orig_ws)
            or validate_mode(orig_ws)
            or (nprocs > 1 and not mpiexec)
        ):
            restore_shared(kept, work, sim, records)
            continue
        problems += run_and_compare(
            kept, work, sim, records[sim][0], mf6, nprocs, mpiexec, timeout, label="control"
        )
        if not terminated_normally(work / sim):
            restore_shared(kept, work, sim, records)
    return problems


CONTROL_DIR = "_control"


def control_note(kept: Path, work: Path, mf6: str, mpiexec=None, timeout=600.0) -> str:
    """For a failed case: whether the original input, re-run unchanged with
    MODFLOW 6 (in `work / CONTROL_DIR`), reproduces the original run."""
    head = "control (the original input re-run unchanged)"
    try:
        problems = control(kept, work / CONTROL_DIR, mf6, mpiexec, timeout)
    except Exception as e:
        return f"{head}: not run: {_err(e)}"
    if not problems:
        return f"{head}: reproduces the original run, so the differences come from the re-write"
    return (
        f"{head}: differs too, so MODFLOW 6 doesn't reproduce its own run here "
        f"(see {CONTROL_DIR}):\n" + "\n".join(problems)
    )


class PartlySkipped(UserWarning):
    """Some of a case's simulations were skipped, others compared."""


def warn_skipped(skipped: list[str]) -> None:
    if skipped:
        warnings.warn("; ".join(skipped), PartlySkipped, stacklevel=2)


class RoundTripSkip(Exception):
    pass
