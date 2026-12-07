"""
NetCDF input written by MODFLOW 6 and by flopy4 for a kept test
simulation, each run and compared with the original (text input) run, and
with each other.

For a NetCDF format (structured or layered), each kept simulation is
copied twice:

- flopy4: loaded and written by flopy4 with its package arrays in
  `<model>.input.nc`;
- mf6: run in validate mode with every package that can export its arrays
  doing so, to `<model>.export.nc`, and its package files changed to read
  those arrays with the NETCDF keyword (`enable_export`,
  `use_netcdf_input`, ported from MODFLOW 6's autotest).

Each copy is run and its output compared with the original run's. Then
the two files' arrays are compared with each other, and with the arrays
flopy3 loads from the original text input.
"""

import warnings
from pathlib import Path

import numpy as np

from . import mf6_input
from .roundtrip import (
    PartlySkipped,
    RoundTripSkip,
    listing_files,
    ncpus,
    prepare,
    restore_shared,
    rewrite,
    run,
    run_and_compare,
    sim_skip_reason,
    terminated_normally,
    variant_skip_reason,
    warn_skipped,
)

# name file option giving the file a model's arrays export to
EXPORT_OPTION = {"structured": "NETCDF_STRUCTURED", "layered": "NETCDF_MESH2D"}

# layer index arrays, which MF6 exports 1-based and flopy holds 0-based
INDEX_ARRAYS = {"irch", "ievt"}


def flopy4_file(mname: str) -> str:
    return f"{mname}.input.nc"


def export_file(mname: str) -> str:
    return f"{mname}.export.nc"


# MODFLOW 6's own export (validate mode)


def _insert_option(lines: list[str], option: str) -> list[str]:
    span = mf6_input.block_span(lines, "OPTIONS")
    if span is None:
        return ["BEGIN OPTIONS", f"  {option}", "END OPTIONS", ""] + lines
    return lines[: span[1]] + [f"  {option}"] + lines[span[1] :]


def _is_netcdf_option(line: str) -> bool:
    """Whether a name file line gives a NetCDF export (and output) file."""
    toks = mf6_input.tokens(line)
    return bool(toks) and toks[0].upper() in EXPORT_OPTION.values()


def _has_option(lines: list[str], option: str) -> bool:
    return any([t.upper() for t in mf6_input.tokens(ln)] == [option] for ln in lines)


def enable_export(ws: Path, netcdf_format: str) -> tuple[list[str], set[str]]:
    """Make each model that can export its package arrays to a NetCDF
    file in validate mode do so: the model name file names the file (in
    place of any it named), and every package that can export its arrays
    gets the EXPORT_ARRAY_NETCDF option. Returns the names of the models
    exporting, and the `<model>/<package>` names and types of their
    packages that can't."""
    exporting, unexported = [], set()
    for mtype, namefile, mname in mf6_input.models(ws):
        option = EXPORT_OPTION[netcdf_format]
        if option.lower() not in mf6_input.dfn_names(f"{mtype}-nam", "options"):
            continue
        exporting.append(mname)
        nam = [ln for ln in mf6_input.read_lines(ws / namefile) if not _is_netcdf_option(ln)]
        nam = _insert_option(nam, f"{option} FILEOUT {export_file(mname)}")
        (ws / namefile).write_text("\n".join(nam) + "\n")
        for ptype, fname, pname in mf6_input.packages(ws, namefile, mtype):
            lines = mf6_input.read_lines(ws / fname)
            component = mf6_input.component(mtype, ptype, lines)
            if not component:
                continue
            if "export_array_netcdf" not in mf6_input.dfn_names(component, "options"):
                # by name, and by type: flopy4 may write it unnamed
                unexported |= {f"{mname.lower()}/{pname}", f"{mname.lower()}/{ptype}"}
            elif not _has_option(lines, "EXPORT_ARRAY_NETCDF"):
                lines = _insert_option(lines, "EXPORT_ARRAY_NETCDF")
                (ws / fname).write_text("\n".join(lines) + "\n")
    return exporting, unexported


def _exported(path: Path) -> set[tuple[str, str, int]]:
    """(package, tag, aux index or 0) of each array in a NetCDF input
    file."""
    import netCDF4

    with netCDF4.Dataset(path) as ds:
        return {
            (
                *var.modflow_input.lower().split("/")[1:3],
                int(var.modflow_iaux) if "modflow_iaux" in var.ncattrs() else 0,
            )
            for var in ds.variables.values()
            if "modflow_input" in var.ncattrs()
        }


def _read_arrays(lines: list[str], block: str, names: set[str], exported: set[str]) -> list[str]:
    """`lines` with each exported array given in a `block` block (every
    one, for PERIOD) read with NETCDF in place of its control and data
    lines. An array given another way, such as a TIMEARRAYSERIES entry,
    is kept."""
    out, inside, skip = [], False, False
    for line in lines:
        tokens = mf6_input.tokens(line)
        upper = [t.upper() for t in tokens]
        if upper[:2] == ["BEGIN", block]:
            inside = True
        elif upper[:2] == ["END", block]:
            inside, skip = False, False
        elif inside and tokens and tokens[0].lower() in names:
            skip = tokens[0].lower() in exported and upper[1:] in ([], ["LAYERED"])
            if skip:
                out.append(f"  {tokens[0]} NETCDF")
                continue
        if not skip:
            out.append(line)
    return out


def use_netcdf_input(ws: Path, orig_ws: Path) -> int:
    """Make each model read its exported arrays from the file
    `enable_export` had it write, instead of from its package files. A
    NetCDF output file the original name file (in `orig_ws`) gave is
    given again. Returns the number of arrays read from NetCDF."""
    n_netcdf = 0
    for mtype, namefile, mname in mf6_input.models(ws):
        fname = export_file(mname)
        if not (ws / fname).is_file():
            continue
        nam = [ln for ln in mf6_input.read_lines(ws / namefile) if not _is_netcdf_option(ln)]
        nam = _insert_option(nam, f"NETCDF FILEIN {fname}")
        for ln in mf6_input.read_lines(orig_ws / namefile):
            if _is_netcdf_option(ln):
                nam = _insert_option(nam, ln.strip())
        (ws / namefile).write_text("\n".join(nam) + "\n")
        exported = _exported(ws / fname)
        for ptype, pfile, pname in mf6_input.packages(ws, namefile, mtype):
            original = mf6_input.read_lines(ws / pfile)
            lines = [
                ln
                for ln in original
                if [t.upper() for t in mf6_input.tokens(ln)] != ["EXPORT_ARRAY_NETCDF"]
            ]
            component = mf6_input.component(mtype, ptype, lines)
            if component:
                aux = mf6_input.aux_names(lines)
                tags = set()
                for p, tag, iaux in exported:
                    if p in (ptype, pname):
                        tags.add(aux[iaux - 1] if tag == "aux" and iaux else tag)
                for block in ("griddata", "period"):
                    names = mf6_input.dfn_names(component, block) | set(aux)
                    lines = _read_arrays(lines, block.upper(), names, tags)
                n_netcdf += sum(
                    [t.upper() for t in mf6_input.tokens(ln)][1:] == ["NETCDF"] for ln in lines
                )
            if lines != original:
                (ws / pfile).write_text("\n".join(lines) + "\n")
    return n_netcdf


# array comparisons


def _variables(path: Path) -> dict[tuple[str, int, int], tuple[tuple[str, ...], np.ndarray]]:
    """(dimensions, values) of a NetCDF input file's arrays by
    (modflow_input, aux index, layer), layer 0 for an array not split by
    layer; the file is read once."""
    import netCDF4

    arrays = {}
    with netCDF4.Dataset(path) as ds:
        for var in ds.variables.values():
            attrs = var.ncattrs()
            if "modflow_input" not in attrs:
                continue
            key = (
                var.modflow_input.lower(),
                int(var.modflow_iaux) if "modflow_iaux" in attrs else 0,
                int(var.layer) if "layer" in attrs else 0,
            )
            values = np.ma.filled(np.ma.asarray(var[:], dtype=float), np.nan)
            arrays[key] = (var.dimensions, values)
    return arrays


def compare_files(a: dict, b: dict, unexported: set[str] = frozenset()) -> list[str]:
    """Differences between the arrays of MODFLOW 6's and flopy4's NetCDF
    input files for a model. Arrays of the packages in `unexported`
    (`<model>/<package>`), which MODFLOW 6 can't export, are only in
    flopy4's file. `a` and `b` are the files' `_variables`."""
    problems = []
    only_mf6 = sorted(set(a) - set(b))
    only_fp4 = sorted(k for k in set(b) - set(a) if k[0].rsplit("/", 1)[0] not in unexported)
    if only_mf6:
        problems.append(f"only in MODFLOW 6's file: {[k[0] for k in only_mf6]}")
    if only_fp4:
        problems.append(f"only in flopy4's file: {[k[0] for k in only_fp4]}")
    for key in sorted(set(a) & set(b)):
        x, y = a[key][1], b[key][1]
        if x.size != y.size:
            problems.append(f"{key[0]}: shape {x.shape} != {y.shape}")
        elif not np.allclose(x.ravel(), y.ravel(), equal_nan=True):
            problems.append(f"{key[0]}: values differ")
    return problems


def compare_flopy3(variables: dict, model) -> tuple[int, list[str], list[str]]:
    """Compare a NetCDF input file's arrays with those of a flopy3 model
    loaded from the original text input: every GRIDDATA array, and for
    array input (READASARRAYS) the first stress period's slice. Arrays
    flopy3 doesn't hold as values aren't compared, nor grid array
    (READARRAYGRID) PERIOD arrays. Returns (arrays compared, problems,
    arrays not compared with why)."""
    n, problems, uncompared = 0, [], []
    for (inp, iaux, layer), (dims, values) in variables.items():
        _, pname, tag = inp.split("/")
        package = model.get_package(pname)
        if package is None:
            problems.append(f"{inp}: no package {pname} in flopy3")
            continue
        data = getattr(package, tag, None)
        if data is None:
            uncompared.append(f"{inp} (no {tag} in flopy3)")
            continue
        try:
            if values.ndim and "time" in dims:
                readasarrays = getattr(package, "readasarrays", None)
                if readasarrays is None or not readasarrays.get_data():
                    uncompared.append(f"{inp} (grid array input)")
                    continue
                expected = data.get_data(0)
                values = values[0]
                if iaux and expected is not None:
                    expected = np.asarray(expected)[iaux - 1]
                if tag in INDEX_ARRAYS:
                    # flopy3 holds them zero-based; none: the default, layer 1
                    expected = (
                        np.ones(values.shape) if expected is None else np.asarray(expected) + 1
                    )
            else:
                expected = data.array
        except Exception as e:
            uncompared.append(f"{inp} (flopy3: {type(e).__name__})")
            continue
        if expected is None:
            uncompared.append(f"{inp} (none in flopy3)")
            continue
        try:
            expected = np.asarray(expected, dtype=float)
        except ValueError:
            uncompared.append(f"{inp} (not values, e.g. a time-array series)")
            continue
        if layer:
            expected = expected[layer - 1]
        n += 1
        if expected.size != values.size or not np.allclose(
            values.ravel(), expected.ravel(), equal_nan=True
        ):
            problems.append(f"{inp}: differs from flopy3's {pname}.{tag}")
    return n, problems, uncompared


def netcdf_roundtrip(
    kept: Path,
    work: Path,
    netcdf_format: str,
    mf6: str,
    mpiexec: str | None = None,
    timeout: float = 600.0,
    flopy3: bool = True,
) -> list[str]:
    """
    Write NetCDF input for each simulation of a kept test workspace with
    MODFLOW 6 (export) and with flopy4, run each, and compare: each run's
    output with the original's, the two files' arrays with each other, and
    (if `flopy3`) each file's arrays with flopy3's. Returns the problems
    found; raises `RoundTripSkip` when nothing can be compared.
    """
    kept = kept.resolve()
    fp4_work, mf6_work = work / "flopy4", work / "mf6"
    sims, records = prepare(kept, fp4_work)
    prepare(kept, mf6_work, records)
    problems, skipped, ran = [], [], 0
    for sim in sims:
        orig_ws = kept / sim
        reason = None
        if listing_files(orig_ws):
            reason = sim_skip_reason(orig_ws) or variant_skip_reason(orig_ws, netcdf_format)
            nprocs = ncpus(orig_ws)
            if not reason and nprocs > 1 and not mpiexec:
                reason = f"parallel ({nprocs} processes), no --mpiexec"
            if reason:
                skipped.append(f"{sim}: {reason}")
        if reason or not listing_files(orig_ws):
            for w in (fp4_work, mf6_work):
                restore_shared(kept, w, sim, records)
            continue
        outputs = records[sim][0]
        ran += 1
        models = [m for _, _, m in mf6_input.models(orig_ws)]

        # flopy4
        fp4_ws = fp4_work / sim
        try:
            rewrite(fp4_ws, netcdf_format)
        except Exception as e:
            problems.append(f"{sim}: flopy4 write failed: {type(e).__name__}: {e}")
            fp4_ws = None
        if fp4_ws is not None:
            try:
                problems += netcdf_keyword_problems(fp4_ws, sim)
                problems += run_and_compare(
                    kept, fp4_work, sim, outputs, mf6, nprocs, mpiexec, timeout, "flopy4"
                )
            except Exception as e:
                problems.append(f"{sim}: flopy4 comparison failed: {type(e).__name__}: {e}")
        if fp4_ws is None or not terminated_normally(fp4_work / sim):
            restore_shared(kept, fp4_work, sim, records)

        # MODFLOW 6 export, by the models that can (not PRT, for one)
        mf6_ws = mf6_work / sim
        exporting, unexported = [], set()
        try:
            exporting, unexported = enable_export(mf6_ws, netcdf_format)
            if not exporting:
                mf6_ws = None
            else:
                proc = run(mf6_ws, mf6, nprocs, mpiexec, timeout, ("--mode=validate",))
                missing = [m for m in exporting if not (mf6_ws / export_file(m)).is_file()]
                if missing:
                    tail = "\n".join(proc.stdout.splitlines()[-10:])
                    raise RuntimeError(f"no export for {missing}\n{tail}")
                if not use_netcdf_input(mf6_ws, orig_ws):
                    raise RuntimeError("no array read from the export")
                problems += run_and_compare(
                    kept, mf6_work, sim, outputs, mf6, nprocs, mpiexec, timeout, "mf6 export"
                )
        except Exception as e:
            problems.append(f"{sim}: mf6 export failed: {type(e).__name__}: {e}")
            mf6_ws = None
        # not run (no model exports, e.g. PRT), or failed
        if mf6_ws is None or not terminated_normally(mf6_work / sim):
            restore_shared(kept, mf6_work, sim, records)

        # the files' arrays, each file read once
        files = {}
        for m in models:
            for label, ws, fname in (
                ("flopy4", fp4_ws, flopy4_file(m)),
                ("mf6 export", mf6_ws, export_file(m)),
            ):
                if ws is not None and (ws / fname).is_file():
                    files[m, label] = _variables(ws / fname)
            if (m, "flopy4") in files and (m, "mf6 export") in files:
                diffs = compare_files(files[m, "mf6 export"], files[m, "flopy4"], unexported)
                problems += [f"{sim}: {m} files: {p}" for p in diffs]

        if flopy3:
            problems += _check_flopy3(orig_ws, sim, models, files)
    if not ran and not problems:
        raise RoundTripSkip("; ".join(skipped) or "no simulation run by MODFLOW 6")
    warn_skipped(skipped)
    return problems


def netcdf_keyword_problems(ws: Path, sim) -> list[str]:
    """flopy4's NetCDF input read as text: any array MODFLOW 6 can read
    from NetCDF that a package file gives without the NETCDF keyword. A
    time-array series can't be NetCDF input, so isn't one."""
    _, text, _ = mf6_input.netcdf_keyword_check(ws)
    return [f"{sim}: flopy4 wrote {t} as text, not NETCDF" for t in text]


def _check_flopy3(orig_ws, sim, models, files: dict) -> list[str]:
    """Compare each file's arrays (`files`: `_variables` by (model,
    label)) with flopy3's, loaded from the original text input."""
    import flopy

    try:
        sim3 = flopy.mf6.MFSimulation.load(sim_ws=str(orig_ws), verbosity_level=0)
    except Exception as e:
        # flopy3 may be older than the MODFLOW 6 under test
        msg = str(e).splitlines()[0] if str(e) else ""
        warnings.warn(f"{sim}: flopy3 load failed, arrays not compared: {type(e).__name__}: {msg}")
        return []
    problems = []
    for m in models:
        model = sim3.get_model(m)
        for label in ("flopy4", "mf6 export"):
            variables = files.get((m, label))
            # a file of no arrays, e.g. flopy4's for a PRT model
            if not variables:
                continue
            n, probs, uncompared = compare_flopy3(variables, model)
            problems += [f"{sim}: {m} {label} vs flopy3: {p}" for p in probs]
            if uncompared:
                warnings.warn(
                    f"{sim}: {m} {label}: not compared with flopy3: {', '.join(uncompared)}",
                    PartlySkipped,
                    stacklevel=2,
                )
            if not n:
                problems.append(f"{sim}: {m} {label}: no array compared with flopy3")
    return problems
