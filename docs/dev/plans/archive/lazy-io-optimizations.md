# Lazy I/O benchmarks and optimizations

Optimizations of flopy4's lazy (dask) I/O, found by benchmarking a large
structured model saved as an iMOD Python dump, and compared with iMOD Python
writing the same dump. The model can't be shared; anything here runs on any
model saved with iMOD Python's `Modflow6Simulation.dump` (one structured flow
model; DIS, NPF, STO, IC, RCH, OC, RIV, DRN, GHB; HFB skipped).

## Harness

On `local-bench` (two commits):

- `--bench-local NAME=PATH` (repeatable), `--bench-local-subset F` (a centre
  crop of rows and columns), `--bench-local-no-memory` (skip the fresh
  interpreter run that measures peak RSS; it about doubles a run). Options in
  `benchmarks/conftest.py`; the `bench-local` pixi task.
- `benchmarks/local/`: `_local.py` (builders by name, and `Op`: build, write
  binary or text, NetCDF, load, rewrite), `_worker.py` (memory in a fresh
  process), `test_local.py`, and `imod_dump.py`, the builder named `imod`: a
  dump as grid packages (RIVG, DRNG, GHBG) or, with `form="list"`, the list
  packages `grid_to_list` makes of them; from dask or numpy.
- `-m "not slow"` skips the text and NetCDF writes.

```sh
pixi run -e dev bench-local --bench-local imod=/abs/path/to/dump \
    --bench-local-subset 0.5 -m "not slow" [--bench-local-no-memory]
```

On `imod-compare` (on `local-bench`): an optional pixi env `imod` (iMOD Python
1.2.0 alone, array libraries pinned to the dev env's) and
`benchmarks/local/imod_write.py DUMP OUT [SUBSET]`, which crops as the builder
does, writes binary, and prints times, peak RSS, files and bytes. iMOD Python
was audited before running (wheel hash matches PyPI; no install-time code; no
network or subprocess but `run` and sample data).

Scratch scripts ([`data/lazy-io/`](../xarray/data/lazy-io/), run from `bench-check`, dump
path as first argument): `profile_dask.py` (profile and Zarr read counts of a
build and write; `SYNC=1` single-threaded, `NOPROF=1` timing only, `PKG=` to
list a store's selections), `profile_netcdf.py`, `graph_layers.py` (each
computed band's dask graph by layer), `count_reads.py`, `list_write_reads.py`
(which flopy4 code reads a variable), `heads_grid_vs_list.py` (MF6 heads from
both forms; identical), `density.py`, `scalars.py`, `inspect_dump.py`, and
synthetic probes `band_names.py`, `write_reads.py`, `reshape_tasks.py`.

## Fixes

Local branches, unpushed, each with a test that failed before its fix
(red/green). Based on the out-of-core stack at `a3c4ca92`, not the latest
`develop`.

- `wide-bands` (off `streaming-writes`). Flopy4 holds a grid period array
  flat, `(nodes,)`, so a dask array's chunks stop following the store's, and
  `Bands` computed one layer per compute: a store chunk of several layers was
  read once per layer. `Bands` now computes as many first-axis chunks as fit
  in dask's `array.chunk-size` together, so each store chunk is read once.
- `list-fit-once` (off `lazy-lists`). The binary fit check skipped for lazy
  rows; they're checked as written, and a table that doesn't fit is written
  as text with a warning (keeping its `.bin` name; such rows MF6 couldn't
  read as text either).
- `active-cells-once` (off `lazy-lists`). A dask idomain was read whole once
  per package and again in the period check; now kept by dask name (latest
  four).
- `list-hash-columns` (off `lazy-lists`). Hashing all-number rows from their
  columns (same digest); an eager load of a binary list reads by column.
- `layer-chunks` (off `a3c4ca92`). A dask grid period array is rechunked whole
  along all but its first axis before flattening, keeping first-axis chunks;
  flattening as chunked cut rows and regrouping cost many small tasks.
- `grid-to-list` (off `lazy-lists`). `grid_to_list` (grid package to its list
  package, rows read lazily); rows counted from the array that sets a
  block's boundary cells, as MF6's grid loader does; and a paragraph in
  `docs/dev/sdd.md` on how this differs from iMOD Python (below).
- `list-widths` (on `grid-to-list`). `LazyTable` takes column widths instead
  of reading row 0; building read the first chunk of every array per period.
- `list-kept-cells` (on local base `list-kept-cells-base`, `grid-to-list` with
  `lazy-periods` merged; needs `lazy-periods`, without which period states
  are eager and the test can't fail). Counting a period's rows holds its
  boundary nodes and the cell array's values there, and rows read the
  block's other arrays as given, not as period states (a lazy period state is
  `where(cells, a, fill)`, so reading any array through it read the cell
  array again). Second commit: each chunk's held cells are dropped once its
  rows are first read, so a written list holds only its counts.
- `check-in-write` (on local base `check-in-write-base`: `constant-period-checks`,
  `lazy-periods`, `wide-bands`). A grid package with dask period arrays is
  checked after its write from what the write computed (`Bands` reports to a
  `Watch`), not by computing them again. A lazy package failing the check may
  leave files written (decided).
- `local-bench`, `imod-compare`: the harness, above.
- `bench-check`: local integration branch, all of the above merged (one merge
  commit); for measuring only, never push.

## Findings

- After the fixes, writing the list form from dask takes about as long as
  iMOD Python writing the same dump (equal within noise at the subsets tried),
  at peak memory within about 5 to 15% of iMOD's (iMOD's own peak varied by
  about 10% between runs). Measured at one subset, one run each.
- iMOD Python writes fewer bytes only because of the benchmark's inputs: a
  per-layer constant broadcast to the full grid (iMOD writes LAYERED
  CONSTANT), and DELR/DELC given as arrays. Boundary list files are the same
  size. Our extra files are DIS arrays written LAYERED (same bytes).
- Representation (in the SDD): iMOD Python keeps boundary data grid-shaped in
  its `Dataset` and makes lists only while writing, counting MAXBOUND in a pass
  of its own, so it reads the cell variable twice and nothing at load. Flopy4
  represents packages as their DFNs define them; a converted list is a real
  list with a length, so converting from lazy arrays reads the cell array at
  build. Held cells save the write a second read and are freed as written.
- Dask overhead in the grid write: no flopy4 fix. Single-threaded, the write
  is Zarr decoding, two needed copies (flattening, and joining a band's
  chunks), and dask's per-task cost, mostly `dask.order` run on each fused
  task. Most of the graph is the input's: xarray `reindex` (padding packages
  with fewer layers) and `fillna`. The same arrays built with `da.where` and
  `da.full` padding wrote identical files about 20% faster. The benchmark
  keeps the idiomatic xarray form, as a user would write it.
- Grid form writing period blocks of all no-data where numpy writes empty
  ones: not worth fixing. Only seen in crops; MF6 reads both as no stress;
  fixing it means computing a period's arrays before writing any.
- NetCDF export is dense by design: MF6's own export writes the input in
  effect every period, and flopy4 matches it (#552); MF6's input reads the
  slot of each period with a block. At small crops the time is dask's
  per-task cost on tiny chunks; at larger ones it's bound by bytes written.
  Peak memory no longer grows much with the model (it did before the fixes).
  Not run at full size.
- Counting rows during the write instead of at build would read the same
  chunks and need a `LazyTable` without a length; not pursued.

## Next

1. Done: the fixes were regrouped into the lazy arrays stack's PRs (see
   [`lazy-arrays-stack.md`](../xarray/lazy-arrays-stack.md)); "Opening PRs" below is
   superseded by it.
2. Optional: a run at a larger subset to confirm, and repeated memory runs
   against iMOD Python. Needs `local-bench`.
3. SY default: closed, no change. MF6 stops with "SY not found" if SY is
   absent and any cell is convertible, so filling the DFN's 0.15 never makes
   a model run differently; it only lets through a model MF6 would reject. Flopy4
   keeps filling DFN defaults for inputs MF6 requires, as flopy3 does.

## Opening PRs

None is ready to open as is. Each needs these steps; no rebase has been tried
yet, so the size of the conflicts is unknown.

- Remotes. A clone of the bundle has the bundle as `origin`. Add the fork
  (push there) and upstream (fetch `develop` from there), and check the
  machine reaches GitHub. Push only to the fork.
- Prerequisites first. Only `layer-chunks` sits on the base itself.
  `wide-bands` is on `streaming-writes`; `list-fit-once`,
  `active-cells-once`, `list-hash-columns` and `grid-to-list` are on
  `lazy-lists`; `local-bench` is on `grid-to-list`'s first two commits (it
  uses `grid_to_list`), and `imod-compare` on `local-bench`. The out-of-core stack (`streaming-writes`, `lazy-lists`,
  `lazy-periods`, `constant-period-checks`, ...; see
  [`out-of-core-refresh.md`](out-of-core-refresh.md)) is unmerged, so a PR opened on it before it
  merges shows the stack's changes in its diff.
- Rebase. Every branch is based on `a3c4ca92`; rebase on the latest `develop`
  once its prerequisites are in. `develop` gained #554 (period states
  independent of the object model), likely conflicting with `lazy-periods`
  and `list-kept-cells` in the period-state code. Rerun each branch's
  targeted tests after.
- Local bases. `check-in-write` sits on `check-in-write-base` (a merge of
  `constant-period-checks`, `lazy-periods`, `wide-bands`), and
  `list-kept-cells` on `list-kept-cells-base` (`grid-to-list` with
  `lazy-periods`). Once those merge, rebase the branch's own commits onto
  `develop` (`git rebase --onto develop <base> <branch>`) and drop the base;
  never open a PR with a local base in it.
- Lock file. `imod-compare` changes `pixi.lock`; after a rebase it will likely
  conflict. Take `develop`'s lock, reapply the `pyproject.toml` change and
  re-solve with `pixi install -e imod` (fetches packages).
- `bench-check` is for measuring only: rebuild it from the rebased branches if
  needed, never push it.

Order: `layer-chunks`, `wide-bands`, `list-fit-once`, `active-cells-once`,
`list-hash-columns` (each once its stack branch merges); `grid-to-list`, then
`list-widths`; `check-in-write` after `constant-period-checks`, `lazy-periods`
and `wide-bands`; `list-kept-cells` after `grid-to-list` and `lazy-periods`;
`local-bench` after `grid-to-list`; `imod-compare` if wanted.
