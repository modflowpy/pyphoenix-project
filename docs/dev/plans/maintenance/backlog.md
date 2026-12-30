# Backlog

Small open items that don't belong to a live plan, checked against
develop `9fc11be7a`. Earlier lists, with the items since done, are in the
archive: [`followups-after-row-layout.md`](../archive/followups-after-row-layout.md),
[`open-followups.md`](../archive/open-followups.md) and
[`dead-code-audit.md`](../archive/dead-code-audit.md).

## Structural changes that remove constraints

Three, in [`factoring.md`](../dfn-spec/factoring.md#three-structural-changes): variant flags
(`readasarrays`, `readarraygrid`) become class constants; options like `boundnames` and `MODELNAMES`
are derived from what they describe; and each fact gets one encoding (`valid` and `Literal`).

## Merge `Item` into `Record`

`class Item(Record)` (`flopy4/mf6/item.py`) still overrides the row codec.
Since #479, list rows can also be stored as columns in `ItemTable`
(`item_table.py`), so the merge has to cover that path too. The design is
in [`record-unify.md`](../lists/record-unify.md).

Merging gives one codec for row and line records. It has to carry over:
- from `Item`: count-sized arrays, 1-based index and cellid, union columns,
  time series, the trailing boundname, `_columns` order;
- from `Record`: the plain forms `convert` accepts, nested records, tagged
  values.

`Item` then becomes an alias or goes away. Large; its own branch, with full
CI.

## Bound references and periods

A list or grid entry's bound number is a position within one period (see
[`overview.md`](../dfn-spec/overview.md#what-can-be-referred-to)), and flopy4
doesn't treat it that way yet:

- **Checks:** `_role_keys` (`flopy4/mf6/keys.py`) checks a `<=dim` key against
  the dimension, or the longest list in any period. An MVR or SPC row that
  names a position with no entry in its own period passes. It should check
  against the referring row's period, once the period's rows can be found.
  It should warn, not raise, as `_check_periods` does for harmless input. From
  reading MF6, not a run, a number is only checked against `maxbound`
  (`Mover.f90`, `prepare`; `check_flow_package` in `TspSpc.f90`), so such a row
  does nothing. A row's own period is the simple check. It misses an MVR row
  carried into a later period where the target has fewer entries, and no check
  can tell that a position now names a different entry.
- **Editing:** warn when an edit shifts positions that MVR or SPC rows refer to
  in that period: inserting, deleting or reordering rows, or changing a grid
  package's active cells. `PeriodRows` sees a whole period being assigned, but
  not an in-place edit of its rows, and grid arrays can be edited in place too.
  So decide first whether this is worth a proxy, or should be a documented
  hazard.

Small to medium, without a proxy.

## Link check for `docs/dev`

From the [plan audit](../archive/plan-audit.md#s5-broken-or-stale-references). A check of
relative links and anchors would stop dead ones coming back. It doesn't catch
references to quoted section names or "step N". It needs a home: CI runs only
for `main` and `develop`, ignores `**.md` changes, and `develop` has no
`docs/dev/plans`, so a job there would miss most of the docs. A job on
`dev-plans` or a pre-commit hook would cover them. Small; decide where first.

## flopy3 adapter: lists besides stress period data

From [`dead-code-audit.md`](../archive/dead-code-audit.md). #531 wrapped
stress period data for flopy3's `DataListInterface`, but not `packagedata`
or `connectiondata`, which flopy3's SFR/LAK/MAW/UZF `plot_bc` reads. Do it
here, or through the neutral protocol in flopy3 (3.x item 2 of
[`replacing-flopy-mf6.md`](../integration/replacing-flopy-mf6.md)).
