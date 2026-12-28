# Lazy arrays stack: PR groups and what's next

The out-of-core stack ([out-of-core-refresh.md](out-of-core-refresh.md)) and
the lazy I/O optimizations ([lazy-io-optimizations.md](lazy-io-optimizations.md))
were rebased onto `develop`
at `679e6f29` (#577) and regrouped into five PRs, each stacked on the one
before. Only the first is pushed.

Worktree: `~/dev/pyphoenix-ooc-stack` (dev env installed there). The
original handoff commits are kept as `handoff/*` remote-tracking refs in the
main clone (fetched from the lazy I/O bundle, a superset of the other).

## Groups

1. `lazy-arrays` (`063f8b76`, pushed to the fork, PR not yet opened):
   `out-of-core`, `streaming-writes` with `wide-bands` folded in,
   `lazy-periods`, `check-lazy-periods`, `lazy-grid`, `lazy-netcdf`,
   `inactive-cell-periods`, `constant-period-checks`, and from the lazy I/O
   set `layer-chunks`, `check-in-write`, `active-cells-once`. 17 commits,
   about +1550/-320. Compare:
   https://github.com/modflowpy/pyphoenix-project/compare/develop...wpbonelli:lazy-arrays
2. `faster-writes` (`0f953923`, on `lazy-arrays`): lists written in batches
   (`streaming-lists`, 3 commits), numbers formatted by pyarrow
   (`fast-text-writer`). Same commit as local `fast-text-writer`.
3. `lazy-load` (`486f1081`, on `faster-writes`): array files loaded lazily,
   FACTOR 1 taken as none.
4. `lazy-lists` (`4a1262ac`, on `lazy-load`): lazy period lists, plus
   `list-fit-once` and `list-hash-columns` from the lazy I/O set.
5. `grid-lists` (`ef86b820`, on `lazy-lists`): `grid-to-list`,
   `list-widths`, `list-kept-cells`.
6. `large-model-guide` (`cbe8bfa0`, on `lazy-lists`): the user guide, last.

None of 2-6 can be applied to `develop` alone: the batched list writes build
on the writer restructuring in `streaming-writes` (tried; conflicts in four
writer files), and everything after uses `Slabs`. `local-bench` and
`imod-compare` (benchmark harness, on `grid-to-list`) aren't rebased; they're
optional, and `imod-compare` changes `pixi.lock`.

The 13 per-branch copies first pushed to the fork were deleted. Stale local
branches (`out-of-core`, `streaming-writes`, `lazy-periods`, ...) remain in
the worktree, unused.

## Decisions

- One PR for the array side instead of four: same story, and they edit the
  same lines (`period_arrays.py`, `package.py`), so separate PRs meant a
  rebase after each merge. `check-in-write` went in because it rewrites the
  check this PR adds (check, then write reads again).
- `Bands` renamed `Slabs`, folded into the writer commit so the old name is
  in no commit. A slab is whole first-axis chunks with every chunk across the
  other axes (whole layers), as many as fit in dask's `array.chunk-size`: MF6
  reads C order, so a writer needs whole layers. Not `dask.blocks[i]`, since
  a slab can hold several first-axis chunks.
- `Watch` renamed `Recorder` (`add` to `record`, `found` to `results`,
  `watching` to `recording`, `same_as` to `derived`, the check's `found`
  argument to `computed`), docstrings rewritten in the user's voice. The
  distinct-mask key now includes the mask's length.
- After #568 (grid-shaped, LAYERED writes, a file per layer), kept
  `develop`'s behavior: a lazily loaded array copied to another field is
  written LAYERED, so it's read a layer at a time rather than copied whole.
  Tests that relied on the old behavior say `layered=False`.

## Fixes made while rebasing

- `Slabs(data, skip=...)`: a LAYERED write computed a whole slab even when
  some of its layers were kept as their own files, reading those for
  nothing. Both writers pass the kept layers. In the lazy-load commit.
- Memory tests set dask's chunk size to one layer, since a slab may now hold
  up to `array.chunk-size`.
- `constant-period-checks` dropped an `_is_dask` import `lazy-periods` uses.
- `list-hash-columns` had 4 mypy errors already in the handoff branch,
  fixed in its commits.

## Next

Status 2026-12-28: `lazy-arrays` merged as #580, `faster-writes` as #581,
`lazy-load` as #582, and the peak-test fix as #585. `lazy-lists` (4 commits),
`grid-lists` (7, on `lazy-lists`) and `large-model-guide` (1, on
`lazy-lists`) are rebased onto #582 and pushed to the fork, PRs not yet
opened. Open them in order, each after the one before merges, rebasing the
rest onto `develop` (squash merges, so `--onto upstream/develop <old base>`).
`develop` has since gained #583, #585 and #586, so rebase `lazy-lists` first.

The faster-writes peak tests use one bound for every format, half of what
the added chunks' values take: binary's two-chunk bound failed under xdist
when other test files shared the worker.

Drop `refs/tmp/lazy-arrays-v1` and `-v2`, the stale local branches and the
`repro_peak*.py` scripts in the worktree once done.
