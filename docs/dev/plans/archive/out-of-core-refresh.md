# Out-of-core: decisions and next branches

The design is `docs/dev/plans/xarray/out-of-core.md` on `dev-plans`. This is the
working note for carrying it out. Measured on `a3c4ca92` (origin/develop,
2026-12-14). Scripts are in [`data/out-of-core-refresh/`](../xarray/data/out-of-core-refresh/); run them from a
worktree with `pixi run --frozen -e dev python <script> [scratch dir]`.

## Re-measured

November's write numbers hold: open/close text stays about 3 MB from 4 to 64
layers; inline is about 5x the array and binary about 2x, both growing with
`nlay`. Period arrays' `to_xarray` and NetCDF still compute everything, now in
`period_state.py` (`_layer_states`, `_grid_states`). The doc's other line numbers
are stale.

## Decisions

- **Construction first**, before streaming writes: it sets the floor every later
  measurement sits on.
- **Elevations are lazy if `botm` is.** A numpy `botm` still gets numpy ones,
  three more full arrays. Accepted, since FUNC-8 is about lazy data.
- **Scalar griddata: store as given, expand on read.** Recorded in
  `layout-logical-decisions.md` #226 on `dev-plans`, with the alternatives.
  `npf.k` gives a read-only `np.broadcast_to` view once the dims resolve, and a
  0-d array until then. Prototype: `scalar_on_access.py`, NPF only.

## Branches

1. **`out-of-core`** (`5faa703e`, off `a3c4ca92`): done. Elevations lazy and
   shared, for DIS and DISV. `VertexGrid` takes cell centres from `cell2d` with
   `to_world`, because flopy3's `xcellcenters` computes `botm`;
   `vertex_before_after.py` found no differences. A `VertexGrid` with only its
   dimensions now builds, where it raised.
2. **`scalar-internal`** (`09de410c`, off `a3c4ca92`): done. An array held as one
   value, forced `INTERNAL`, is written with a value per cell, by layer for a
   grid package's layered array. Covers griddata, period arrays, aux and TAS
   times, by `array_format` or one field's `ArrayIO`. With no grid it's
   `CONSTANT`; every other format still writes `CONSTANT`.
   - Egress doesn't know the write format, so `_Unstructure.sized` records the
     full sizes on a one-value array, and `annotate_arrays`, which has the
     context, expands it with `expand_dims` (a view, nothing allocated).
   - Conflicts with `layered-records` in `unstructure.py`: the griddata case of
     `field`, and two methods added at the same place. Keep both methods;
     the griddata case takes `layered-records`' dims and `layered` argument,
     wrapped in `self.sized(a, ..., *dims)`. `sized` also calls `_grid_shaped`,
     so it must take `layered` too, or a forced `INTERNAL` scalar of an array
     recorded LAYERED gets the wrong sizes.
3. **`scalar-griddata`** (`9690cce6`, on `scalar-internal`): done. Rebase onto
   develop once `scalar-internal` merges.
   - A data descriptor (`_Griddata`, `package.py`) is put on each griddata array
     field by `Package.__attrs_init_subclass__`. The value as given is in the
     package's `__dict__`; the writer, construction and copies take it there.
   - Dimension lookup and `_set_child_parents` skip array fields, so reading one
     while resolving dims doesn't recurse.
   - Construction must not read griddata through the attribute: that resolves
     dims, which counts lists not coerced yet (a DISV's columnar `vertices`
     gave NVERT 3).
   - `array_eq` compares two constants by value, so equality doesn't depend on
     the grids. The inequality seen before was attrs', which calls values of
     different types unequal before `array_eq` runs.
   - A CONSTANT loads as one value, unless LAYERED. `_read_control_record` still
     fills an array first, one at a time.
   - Agreed: a constant is `CONSTANT` under `open/close` and `binary`. So is one
     given an `ArrayIO(path=...)` of its own, with no warning.
   - Three snapshots changed (`test020_NevilleTonkinTransient_cumcond`, `_cumcond_dev`,
     `_thickstrt`): `SY` isn't in the file, so it was its default, 0.15, never
     expanded. No other of the 503 holds griddata as one value.
   - Reading a constant resolves the grid's dims, about 150 us against none for
     an array (`scalar_griddata.py`). A loop reading `npf.k[i]` should take
     `k = npf.k` first.
   - Conflicts, all to keep both sides: `maxbound-no-rows` (its `max(..., 1)`
     line, and this branch's `value =`); `layered-records` (as in 2);
     `dims-follow-appends` (both loops in `__attrs_init_subclass__`);
     `flopy3-adapter-lists` (keep `Flopy3List`, drop `_filled_array` and its imports
     `_DTYPE_MAP`, `period_shape`, `to_field_type`).
   - Not done: checking shapes on attach, so an array that doesn't fit the grid
     fails there. A branch of its own.
4. **`streaming-writes`** (`898c60e6`, off `a3c4ca92`): done. Phase 1 of the
   design, for arrays.
   - `lazy.py` is the one place that knows what a lazy array is (`is_lazy`) and
     reads it by band (`Bands`): the layers sharing chunks are computed at once,
     and kept until the last is read. So a chunk spanning every layer still
     means the whole array in memory.
   - `array_lines` in the writer's `filters.py` replaces the array macro;
     `blocks.jinja` loops over its pieces.
   - Text is formatted 65,536 values at a time, for numpy too.
   - Bytes don't change, against what the design expected: a flat array's pieces
     go on one line. `stream_golden.py` compares two versions over 5440 cases;
     the only differences are lazy 0-d arrays, whose value was left out.
   - `array_eq` keeps its own dask check, since it compares dask's graph names.
   - `stream_time.py`: 5M values take about as long as before.
   - Agreed 2026-12-15: don't reserve `load(chunks=...)` now. Add it with lazy
     loading (phase 3); an optional keyword added later breaks no one's code.
   - Tested and measured on griddata only. Period arrays use the same writer.
   - The result check wasn't rerun on it.
5. **`lazy-periods`** (`6108d858`, off `a3c4ca92`): done. Phase 2, stress-period
   arrays.
   - Dense `(nper, ...)` input: reads a chunk of cells at a time until each period
     has a value, so usually one chunk per period.
   - `to_xarray` and `period_array` compute nothing and their peak doesn't grow
     with periods. A grid array a block leaves out (RIVG's `cond` given once) is
     read a whole period at a time: MF6 refills it by position in the list of
     boundary cells, which depends on every cell.
   - The writer doesn't check a lazy period for no data, so an all-DNODATA one is
     written as given, not as an empty block. MF6 gives the same heads and
     budgets (`period_mf6.py`, WELG and RIVG, 4 cases).
   - The grid rule is written twice in `period_state.py`, numpy and dask; a test
     compares them over random blocks.
   - NetCDF computes everything together here; item 6 makes it lazy.
   - A chunk spanning periods is still read once per period when written.
   - `check_grid_periods` still skips blocks with dask arrays.
   - Uses `_is_dask`; switch to `lazy.is_lazy` once `streaming-writes` merges.
   - `period_audit.py` counts chunks and peaks per operation.
6. **`lazy-netcdf`** (`e21c4fe0`, stacked on `lazy-periods`): done. Griddata and
   period arrays stay dask through `from_model` and `to_xarray`; `to_netcdf`
   computes each chunk once. Structured and layered mesh.
   - Files are identical to the ones numpy arrays give (`netcdf_audit.py`: NPF and
     IC, RCHA, WELG, RIVG; values, dtypes, attributes). With 8 layers of 50,000
     cells and 6 periods, RIVG `from_model` peaks at 1 MB (was 116), `to_netcdf` at
     21 MB (was 64), structured.
   - A layered mesh export has a floor of about 39 MB there, in `to_xarray`: the
     mesh's face coordinates, one layer's worth.
   - A constant is a read-only broadcast view in the exported dataset, not a
     filled array.
   - `Dis.to_grid()` computes a lazy `botm`, so an export with a grid reads it
     twice.
   - Merged into `combined-check` without conflict; related tests pass there.
7. **`lazy-grid`** (`dc880b7a`, three commits, stacked on `out-of-core`, whose lazy
   elevations it needs): done. `to_grid()` keeps a lazy `botm` and `idomain`, and
   the grid's `to_xarray` and a package's `to_dataarray` compute nothing, for DIS
   and DISV.
   - flopy3's grid classes hold a dask `botm`. `zcellcenters` and
     `intersect(z=)` compute it when called; a grid built directly with a dask
     `botm`, or with `from_dis`, already behaved that way.
   - Mesh face centres come from x/y alone: flopy3's `xcellcenters` computes cell
     elevations too. Same values exactly, with offsets and rotation.
   - First commit: `to_dataarray()` of `top`, `botm` or `idomain` raised
     `AttributeError` on a discretization made from a grid, numpy or not.
   - Full NetCDF export on `combined-check` (`botm_export.py`, 16 MB `botm` in 100
     chunks): each chunk read once (was twice). `to_grid` peaks at 1-11 MB (was
     191-246), `to_netcdf` at 14-21. Files match numpy's except for `history`,
     the creation time. `grid_audit.py` counts reads per grid step.
   - Third commit: `delr`/`delc` from a discretization made from a grid kept the
     grid's x/y index, so its `to_xarray()` failed.
   - `dis-to-xarray` (`af321878`, off `a3c4ca92`, not stacked): `Dis`/`Disv`
     `to_xarray()` raised `AlignmentError` with more than one layer. `top` is now
     on `(row, col)` or `(cell)` in the dataset, as in the grid's, for one layer
     too. `to_dataarray("top")` keeps its layer dim of 1. On a model made from a
     grid, `to_xarray()` needs both branches; checked on `combined-check`, which
     has no committed test for it. Add one when the second merges.
   - Seen, not changed, all there before: DIS `intersect(x, y, z)` raises
     `NotImplementedError`, and `VertexGrid.delz` raises `AttributeError`. DISV1D,
     DIS2D, DISV2D and DISU `to_grid()` still compute their arrays.
8. **`check-lazy-periods`** (`c27ef85f`, three commits, off `a3c4ca92`, not
   stacked): done. `check_grid_periods` covers lazy blocks, on write, before any
   file is opened.
   - The design has checks share the write pass, with no extra read. This reads
     each chunk once more instead: arrays with files of their own are written out
     of order, an error would leave part-written files, and it's far less code.
     Agreed 2026-12-15. Described in the design doc (`dev-plans`) and the
     `period_arrays.py` docstring.
   - Measured on `combined-check` (`period_check_cost.py`, RIVG, 12 arrays of 20
     MB on disk): the check takes 0.24 s, most of a 0.26 s binary write and 2-3%
     of a 9.6 s text write. Peak 10 MB. If computing the arrays is slow, that
     cost doubles.
   - One stress array and no aux: nothing to compare, so nothing read.
   - Export to NetCDF doesn't check, as before.
9. The same check for numpy arrays and constants: done, two branches.
   - **`inactive-cell-periods`** (`7fa9a2fb`, on `check-lazy-periods`): numpy
     arrays are checked on write too, not when the package is made. Loading makes
     a package before it has a grid, so a valid file with values missing only in
     inactive cells failed to load, not just to be made
     (`inactive_cells.py`, `inactive_cells_load.py`: load, rewrite and MF6 run).
     Checking at construction when the grid is known was rejected: two places to
     look, and `idomain` can change after.
   - The cost: a mistake in numpy arrays is reported by `write()`, not where the
     package is made. The error names the package.
     Agreed 2026-12-16.
   - **`constant-period-checks`** (`619ffd92`, on that): a period with an array
     given as one value is checked. Before, with `stage` one value and `cond`
     missing some cells, MF6 read 3e30 and stopped; filled forward to the wrong
     cells, it ran normally (`constant_periods.py`).
   - NetCDF export doesn't check, and numpy arrays are no longer checked before it
     either.
10. Streaming lists: done. **`streaming-lists`**, on `streaming-writes`, as it
   changes the same template and filters.
   - What was held: a period's rows as tuples (about 230 bytes a row) and its text;
     for binary, every period's records, all made before the first file was written.
   - Rows are now made and written up to 10,000 at a time. A list can be binary only
     if every row fits, so all are checked first and made again to write. With
     tuples that doubled the time, so binary goes straight from the table's columns.
   - 200,000 WEL rows a period (`list_time.py`), same files before and after:

     | | Time before | after | Peak before | after |
     |---|---|---|---|---|
     | inline, 1 period | 0.20 s | 0.18 s | 46 MB | 4 MB |
     | inline, 4 periods | 0.81 s | 0.71 s | 46 MB | 4 MB |
     | binary, 1 period | 0.06 s | 0.02 s | 41 MB | 1 MB |
     | binary, 4 periods | 0.24 s | 0.07 s | 54 MB | 1 MB |

   - One change to files: an empty period has no blank line between its BEGIN and
     END, as a grid package's already hadn't (`list_edges.py`). MF6 runs it, with
     the same heads inline, open/close and binary (`list_mf6.py`).
   - Rows that aren't held as a table (words or varying lengths, like SFR's
     connections) stream as text too, but the package itself holds them as objects.
   - The lists themselves are still in memory. Reading them as needed is phase 4.
11. The fast text writer. Done 2026-12-16: `fast-text-writer` (`66269434`), on
   `streaming-lists`.
   - pyarrow formats lossless numbers if it's installed, with `repr`'s exact text,
     so no engine option and no file changes. `xarray_extras` was dropped: no
     release since 2024-03, no wheels, no Apple silicon build.
     pyarrow already comes with the `optional` extra, so `pyproject.toml` is
     unchanged.
   - Times are in the design doc, "A faster text writer". Scripts:
     `arrow_proto.py` (prototype and text agreement), `format_engines.py`,
     `text_paths.py` (time by path, with digests), `text_peak.py`,
     `writer_profile.py`.
   - Checked: 5,440 array cases and all list digests the same as before; MF6 gives
     the same heads inline, open/close and binary; 666 related tests pass, and 693
     on `combined-check`. Smoke suite and result check not run. Not timed on a
     real model.
   - The text memory tests compare larger sizes with a wider limit, as threads
     make the peak vary.
   - `float_precision` still uses `savetxt`, and is now slower than lossless.
   - FUNC-20 in `srs.md` says the product "allows choosing" a faster writer. It's
     now automatic; the wording is the user's to change.
12. Lazy loading of arrays (phase 3). Done 2026-12-16: `lazy-load` (`f1876b5e`, two
   commits), on `fast-text-writer`. The user agreed to both points below. The
   design doc's "Load modes" and "Hazards" match it now.

   **As built**
   - `lazy_load.py`: `ArrayFile` (one file, with its size and time) and
     `LoadedArray` (a part per control record), which dask wraps. The dask graph
     keeps the `LoadedArray` under `original-<name>`, so which files an array
     reads, and whether it's as loaded, come from the graph; `ArrayIO` has no new
     setting (`hash` identifies the file). `dask_graph_facts.py` shows this.
   - Fields are flat, so `chunks` takes `"auto"` or `{"layer": n}` only. Rows and
     columns can't be chunks of a flat array.
   - Griddata, writing and period arrays are one branch: period arrays load lazily
     without `lazy-periods` (what reads them afterwards needs it).
   - An edited layer alone goes to a new file. The others are compared with their
     files by value, and left alone if the same.
   - A lazy array marked LAYERED keeps CONSTANT layers, checked as each is written.
   - A `FACTOR` of 1 counts as none. flopy3 writes `FACTOR 1.0` on every record, so
     otherwise such a model would be written to new files each time.
   - Merging into `combined-check` conflicts in `unstructure.py` with
     `layered-records` and `scalar-internal`, in 4 places: keep both, with
     `_mark_files(..., given)` outermost.

   **Checked**
   - 56 tests of its own, including an MF6 run giving the same heads. Related
     tests pass on the branch, and 946 on `combined-check`. `test_roundtrip` fails
     on 25 models whose snapshots `streaming-lists` hadn't updated (see item 14).
   - `lazy_real_models.py`: 30 real models with arrays in files, 105 lazy arrays:
     no reads on load, values equal an eager load's, and equal again after writing
     elsewhere and in place. Four read files on write. Two of those share a file
     between FACTORs, which is known. The other two have one array in a file, in RCHA,
     probably an auxiliary one: those lose their file on write, eager too. The large
     models were left out (Biscayne's lists take minutes to load).
   - `lazy_scale.py`: time and memory, in the design doc.
     `lazy_npf_layers.py`: a LAYERED K.
   - Not run: smoke suite, result check, Windows.

   **Known limits**
   - An array passed through `dask.optimize` loses its link to its files, so a
     write could replace one it reads. Reading it afterwards raises.
   - A new file's name (`k_1.dat`) is checked against the simulation's files, not
     others in the directory, so it can replace an unrelated one. The rule for
     files outside the workspace already does this.
   - A changed array's first chunks are computed twice, to compare with its file.

   **What it does.** `load(chunks=...)` reads the input files as now, but for an
   array in an OPEN/CLOSE file it records the file and reads values when they're
   needed. Writing an unchanged model reads no array values.

   **Decisions**

   - **The keyword.** `chunks=None` (the default) loads as now. `"auto"` gives a
     chunk per layer, split further if dask's chunk size limit says so. A mapping,
     `{"layer": n}`, is also accepted. It's a keyword on `load()` and
     a field of `LoadContext`, which already passes settings down to children.
     It needs dask, and says so if dask isn't installed.
   - **Which arrays.** OPEN/CLOSE arrays with at least a layer's worth of cells:
     griddata and the grid packages' period arrays. Small arrays (`delr`, `delc`)
     and inline ones are read at load. An array with no OPEN/CLOSE record stays
     numpy; one that mixes records by layer is lazy as a whole. A `CONSTANT`
     stays one value. Lists are read at load until phase 4.
   - **The type.** The field holds a dask array, the type every lazy path so far
     is tested with. Differs from the doc: no xarray `BackendArray`. A small
     reader object with a shape, a dtype and indexing is enough for dask, and the
     `engine="mf6"` work (#368) can wrap the same object later, on its own branch.
   - **FACTOR and index arrays** are converted in the reader, so values are the
     same as an eager load's.
   - **Binary files** are read by seeking to the chunk and reading only it. Differs
     from the doc: no `np.memmap`, since an open map blocks replacing or deleting
     the file on Windows.
   - **Text files** can't be read from the middle, so each file is one chunk. With
     a file per layer that's a layer at a time. One text file for all layers is
     read whole when any of it is needed, so it isn't bounded; binary is the
     format for scale.
   - **Assignment.** `npf.k[0] = 5` works on a dask array and stays lazy
     (`lazy_load_facts.py`). The doc says it fails.
   - **Missing or short files fail at load.** Load has to look at each file's size
     and time anyway, so a missing file, or a binary one too short for its array,
     raises there. Bad text raises when read. The doc has all of it at first read.
   - **A file changed after load** raises when next read, or copied. The reader
     keeps the file's size and modification time and compares them each time.
   - **Unchanged arrays aren't decoded on write.** An array is unchanged if the
     field still holds the array the load made (dask names arrays by their
     contents, and any change gives a new name). To the same path, the file is
     left alone; to another workspace, it's copied. This applies if the file would
     be written in the same format. An array with a FACTOR is written from its
     values, since the FACTOR isn't kept. An unchanged layered array also keeps
     its `CONSTANT` layers, which a lazy array otherwise loses.
   - **A write never replaces a file that arrays being written still read.** Say
     `npf.k = npf.k * 2` after a lazy load, then a write to the same workspace.
     The new values go to a new file beside the old one, with a suffix, and a
     warning; `strict` raises. This is the rule files outside the simulation
     directory already follow. Differs from the doc, which writes a temp file and
     swaps it in: the swap succeeds, but `npf.k` then reads its own result and is
     silently doubled again (`lazy_load_facts.py`: 2.0 becomes 4.0). The files to
     protect are found from the arrays of the whole simulation being written, not
     one package's, since one package's array can come from another's file. An
     array the user keeps outside the model isn't seen; reading it afterwards
     raises, as its file changed.
   - **Comparing arrays that share a file** compares dask names first, and only
     reads values if they differ, a chunk at a time.

   **Left out of this branch:** the doc's warning when an eager load is bigger than
   memory (finding the memory available needs another dependency), `engine="mf6"`,
   and flopy3's compat behaviour.

   **Agreed with the user** (2026-12-16): a changed array whose own file it still
   reads goes to a new file with a warning, and `chunks` takes `"auto"` or a
   mapping.

   **Tests.** Lazy load equals eager load, by array form and grid type; a load,
   then a write to the same or another workspace, reads no values; memory stays
   flat as layers grow; a changed source file raises; the `k * 2` case above keeps
   its values over two writes; arrays in two packages that share or derive from one
   file. Run only related tests (user, 2026-12-15), then an MF6 run of a lazily
   loaded and rewritten model.
13. Lazy lists (phase 4). Done 2026-12-16: `lazy-lists` (`0ff5feba`), on
   `lazy-load`.

   Measured (`lazy_list_facts.py`, WEL, 1M rows): loading takes 6.5 s from a 20 MB
   binary file (a row at a time) and 1.5 s from a 31 MB text file. Finding each
   row of the text file, and that it holds only numbers, takes 0.12 s.

   Decisions:
   - The same keyword: `load(chunks=...)` makes lists in OPEN/CLOSE files lazy
     along with arrays. A list's rows are always read up to 10,000 at a time,
     whatever `chunks` says. One switch, as flopy3's `lazy_io` is.
   - Which lists: tabular period lists (one row class, plain columns: WEL, CHD...),
     in a binary file or a text file of only numbers, every row as long. Others
     (boundnames, series' names, comments, SFR's keyword settings) load as before,
     since their words decide options and checks that need every row.
   - Row counts: a binary file's from its size, a text file's from one pass at
     load that also records where every 10,000th row starts. So MAXBOUND and the
     load-time checks read only the first row (for the columns), and a later read
     seeks to its rows.
   - A lazy list is an `ItemTable` subclass, so all code that takes a table
     takes it. `len()` reads nothing, a slice reads its rows, iterating reads a
     batch at a time, a column reads the list.
   - Editing one reads it into memory, after which it's an ordinary table that no
     longer uses the file. The design doc had it read-only. This way code that edits
     rows works the same on lazy and eager models, and the write can replace the
     file in place with no warning. A column or slice taken from a lazy list is a
     read-only copy, so assigning into one raises instead of being lost.
   - Files: as for arrays. Size and modification time are recorded at load, and a
     read raises if they've changed. An unchanged list's file is left alone, or
     copied, with no rows read. No write replaces a file a lazy list still reads.
   - Binary lists are read twice on write (check, then write) only when converted
     from text or built by the user. An unchanged binary list isn't checked.
   - User-built: the same class, from a row class, a row count and a function
     returning the columns of rows `start` to `stop`. A column's type is the first
     row's: numbers must stay numbers, so options and checks need no reads.
   - A list computed from a lazy one (`old[a:b]` with the rate doubled) keeps track
     of the files read through it, so a write in place goes to a new file with a
     warning, as for arrays. It can read a file not known from its first row, so
     lazy rows are written to a file beside the target, which then replaces it. The
     first version wrote straight to the target and destroyed the source.

   As built: `LazyTable` is in `flopy4/mf6/lazy_list.py`, `ListFile` beside
   `ArrayFile` in `lazy_load.py`. Checks: 79 tests, with an MF6 run; 1,208 related
   tests pass; mypy and ruff pass; the round trip fails on the same 25 models as
   `lazy-load` (see item 14). 7 real models, 10 lazy lists (`lazy_real_lists.py`): equal to an
   eager load, also after writing elsewhere and in place, with no rows read but
   each file's first. Not run: the smoke suite, the result check, the large models,
   Windows.

   `lazy_list_scale.py`, WEL, 20 periods of 500k rows, load / write / peak memory
   (about 158 MB of it before loading):

   | | text | binary |
   |---|---|---|
   | eager | 14.7 s / 0.6 s / 863 MB | 69 s / 0.9 s / 2,882 MB |
   | lazy | 1.1 s / 0.1 s / 198 MB | 0.02 s / 0.04 s / 159 MB |
   | lazy, rate doubled by a `LazyTable` | 1.1 s / 3.8 s / 269 MB | 0.02 s / 1.3 s / 178 MB |

   Known limits:
   - Text lists with boundnames, series' names or comments are read at load.
   - `to_dataframe()`, `to_xarray()` and the rows of an edited list are in memory.
   - After a computed list replaces a file it reads, reading it again raises.

   Found, not changed: an eager binary list load is slow (6.5 s per 1M rows) as it
   makes a row at a time. `ListFile.read` reads it by column and could serve both.

14. 2026-12-16: the 25 round-trip failures were `streaming-lists`'s. It writes an
   empty period with no blank line (see item 10), but its snapshots weren't updated.
   The base and `streaming-writes` pass. Updated there (`44c51d06`; the only
   difference is the blank line, 57 times), and the three branches on it rebased.
   All four and `combined-check` pass, 278 each.

15. The user guide (phase 5). Done 2026-12-16: `large-model-guide` (`44cb69c3`), on
   `lazy-lists`: `docs/examples/large-models.py`, executed by `test_examples.py`. It
   passes there and on `combined-check`. Until `lazy-grid` merges, loading `botm`
   lazily and calling `to_xarray()` gives a dask warning about `np.size`.
   - A package holds griddata flat, so a layer is selected through `to_xarray()`,
     which also reads that layer's elevations.

   Left in phase 5: the target model, waiting on the user's external collaborator
   for a real one. Decided 2026-12-16: binary files stay opt-in, whatever an array's
   size, since a default would change which files existing scripts produce.
