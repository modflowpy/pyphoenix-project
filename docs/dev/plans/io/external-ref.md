# Plan: OPEN/CLOSE as a lazy reference

Status: proposed 2026-10-26, not started. Builds on the move of the file
readers into `flopy4/mf6/external.py` (in `develop` since #513). "Today" predates
lazy external arrays (#582): `_read_open_close_values` now also takes `lazy`.

## Goal

The parser turns an `OPEN/CLOSE` control record or block redirect into a
small reference object: what file, and how it's to be read. It does no I/O.
Structuring, which knows the workspace, the dimensions and the field's
type, calls the object to read the file. The parser stays free of file I/O
and model knowledge, and structuring stops picking control records apart
from token rows.

## Today

- **Basic loader** (the only one wired into `Package.load` / `_load_mf6`):
  an `OPEN/CLOSE` line is a generic token row. `structure.py` recognises it
  and pulls out the parts:
  - `_read_control_record` / `_read_open_close_values` / `_strip_quotes`
    for arrays;
  - `_array_format` for the `ArrayIO` (format, path, IPRN) kept for
    round-tripping;
  - `_resolve_open_close_rows` for a list block that's only an `OPEN/CLOSE`
    line.
- **Typed loader** (not wired in yet): the grammar already parses the
  record (`external: "open/close"i filename [factor] [binary] [iprn]`,
  plus `open_close_redirect` for blocks). The transformer emits
  `{"type": "external", "value": Path, "factor": ..., "binary": ..., "iprn": ...}`
  and stops, because resolving the path needs the workspace
  (`typed.py`, comment in `array`). A LAYERED array mixing layers keeps
  each OPEN/CLOSE layer as a bare `Path`.
- **Reading**: `external.read_array_file`, `read_list_file` and
  `read_binary_list_file` take an absolute path and do the reading.

## Design

One frozen attrs class in `flopy4/mf6/external.py`, since the same record
is used for arrays and list blocks and only the consumer knows which:

```python
@attrs.frozen
class OpenClose:
    """An OPEN/CLOSE record: a file to read values or rows from, as
    written, not yet read."""

    path: PurePath          # as written, quotes stripped, not resolved
    binary: bool = False
    factor: float | None = None
    iprn: int | None = None

    def read_array(self, context: LoadContext, dtype, count: int) -> np.ndarray: ...
    def read_rows(self, context: LoadContext, spec=None) -> list: ...
    def array_io(self) -> ArrayIO: ...
```

- `read_array` resolves `path` with `context.resolve` and calls
  `read_array_file`. It does **not** apply `factor`: the caller applies it,
  the same way it does for INTERNAL and CONSTANT. That keeps one place that
  applies factors.
- `read_rows` calls `read_list_file`, or `read_binary_list_file` when
  `binary` (it then needs `spec`; structuring still builds that with
  `_binary_list_row_spec`, since that needs `item_cls`).
- `array_io` replaces `_array_format`'s token parsing for OPEN/CLOSE:
  `ArrayIO(format="binary" if binary else "open/close", path=..., iprn=...)`.
- `LoadContext` stays out of the parser: the object only receives it when
  read.

Open question: should `OpenClose` remember which file it came from, for
error messages ("in gwf.npf: OPEN/CLOSE k.dat: expected 300 values, got
200")? Recommendation: yes, an optional `source` field the transformer sets
when it has one. The basic transformer knows its buffer but not its file
name, so this may need the reader to pass the name down; decide when doing
step 2.

## Steps

### 1. The class

Add `OpenClose` to `external.py` with the three methods, and unit tests for
each (text, binary, quoted path, relative path resolved against a
workspace, too few values). No callers yet.

### 2. Typed transformer emits it

- `external` returns an `OpenClose` instead of the dict; `factor`, `iprn`
  and `binary` are its fields. Quotes are stripped here.
- `open_close_redirect` returns one too.
- A LAYERED array's OPEN/CLOSE layers are `OpenClose` objects, not bare
  `Path`s, so `array` keeps them as they are.
- Update the typed-grammar tests in `test/mf6/test_mf6_reader.py`.

This fits step 3b of [`typed-loader-wiring.md`](../archive/typed-loader-wiring.md) ("Arrays are
`{"control": ..., "data": np.ndarray | Path | scalar, ...}`"): `Path`
becomes `OpenClose`. Do it as part of 3b if that's under way, otherwise on
its own.

### 3. Basic transformer emits it (optional, decide after step 2)

The basic transformer could also turn a row whose first token is
`OPEN/CLOSE` into an `OpenClose`. That would let `structure.py` drop
`_read_open_close_values`, `_strip_quotes`, the OPEN/CLOSE half of
`_array_format`, and the detection in `_resolve_open_close_rows`, before
the typed loader is wired in.

Costs to check first:
- It's a check on every row's first token in the basic transformer's hot
  path. Measure with `pixi run -e dev bench-parse` (ask before running the
  full benchmarks).
- The basic grammar is generic, so it can't tell a real control record from
  a list row that happens to start with the word `OPEN/CLOSE`. No MF6 input
  has such a row, but say so in a comment.

If the cost is noticeable, skip this step: the basic loader's
token-parsing code goes away anyway once the typed loader replaces it.

### 4. Structuring reads through it

- `_read_control_record`: when the record is an `OpenClose`, call
  `read_array` then apply `factor`; take the `ArrayIO` from `array_io()`.
- `_resolve_open_close_rows`: when the block's only content is an
  `OpenClose`, call `read_rows`.
- Delete whatever token parsing the producers no longer need (all of it if
  step 3 is done, else only the typed path's share of it).

## Tests

- Targeted: `test/mf6/test_mf6_external_arrays.py`,
  `test/test_package_load.py` (`test_dis_griddata_open_close_binary_real`
  and the OPEN/CLOSE list tests), `test/mf6/test_mf6_reader.py`,
  `test/mf6/test_mf6_io_roundtrip.py`.
- Round trip: a loaded OPEN/CLOSE array (text and binary) still writes
  back as OPEN/CLOSE to the same file with the same IPRN.
- Ask before running the full suite or `test_mf6_load_all_models.py`.

## Done when

- Neither transformer emits a bare `Path` or an `{"type": "external"}`
  dict for OPEN/CLOSE.
- No code outside `external.py` opens an OPEN/CLOSE file.
- Structuring doesn't parse OPEN/CLOSE tokens (only if step 3 is done;
  otherwise only the basic loader's path still does, until it's retired).

## Not in scope

- **Deferring the read past structuring**, e.g. keeping `OpenClose` in the
  loaded model and reading on first access, or reading big files into dask
  arrays. The object makes that possible later, but it changes what a
  loaded model holds and when errors surface, so it needs its own design.
- Other file references (`TS6 FILEIN`, `OBS6 FILEIN`, etc.): they load
  whole components, not values, and already go through child loading.
