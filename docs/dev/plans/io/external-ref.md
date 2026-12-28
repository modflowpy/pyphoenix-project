# Plan: parse an OPEN/CLOSE record once

Status: done on `open-close-record` (fork), PR #590. Archive once it merges.

## Problem

The basic loader reads an OPEN/CLOSE record, for an array or a list block,
as a generic token row. `flopy4/mf6/converter/ingress/structure.py` picks
that row apart in several places, each stripping the file name's quotes
and looking for `BINARY` / `(BINARY)` on its own:

- the array's values (`_read_open_close_values`);
- the array's round-trip settings: file, binary, IPRN (`_control_io`);
- the list block's rows (`_resolve_open_close_rows`);
- the list block's round-trip settings (`_list_io`);
- on `lazy-lists`, two more: the lazy list's file and its binary check.

FACTOR is parsed once (`_factor`) and shared with INTERNAL, so it stays as
it is.

## Fix

A small frozen attrs record for an OPEN/CLOSE row, parsed once from the
tokens: the file name as written, quotes stripped, not resolved, and
binary. IPRN isn't on it: INTERNAL takes IPRN too, so it stays with the
array's write settings, as FACTOR does. Every place above takes it in place of the row. Reading stays where
it is: `read_array_file` and the lazy array file object (`lazy_load.py`)
for arrays, `read_list_file` / `read_binary_list_file` and the lazy list
for lists. The record does no I/O and holds no `LoadContext`.

It's in `structure.py`, since nothing else needs it.

The parser and transformers don't change: recognising the record stays in
structuring, so there's no extra check in the basic transformer's per-row
path.

## Earlier plan, dropped

The plan from 2026-10-26 had the transformers emit an `OpenClose` object
with `read_array` / `read_rows` methods. Since then:

- #544 merged with the typed loader parked (`typed-loader-parked`), so
  nothing on develop loads through the typed transformer, and changing what
  it emits changes no load. If the typed loader is rebuilt, its `external`
  and `open_close_redirect` rules can emit the record above in place of the
  `{"type": "external"}` dict and bare `Path`s.
- #582 added the lazy array file object, which already holds a resolved
  path, binary and factor and reads on demand, so a `read_array` method
  would duplicate it. Deferring the read past loading, out of scope then,
  is done for arrays (#582) and lists (`lazy-lists`).

## Steps

1. After `lazy-lists` merges, fetch and branch off upstream/develop in a new
   worktree in `~/dev/`.
2. Add the record and its parse, with unit tests: plain, quoted name,
   `BINARY`, `(BINARY)`, IPRN, missing file name (the error the loader
   raises today).
3. Switch each place above to it; delete the duplicated token parsing.

## Tests

`test/mf6/test_mf6_external_arrays.py`, `test/mf6/test_mf6_external_lists.py`,
`test/mf6/test_mf6_lazy_lists.py`, `test/test_package_load.py` (the
OPEN/CLOSE tests), `test/mf6/test_mf6_io_roundtrip.py`. A loaded OPEN/CLOSE
array or list, text and binary, still writes back to the same file with the
same IPRN.
