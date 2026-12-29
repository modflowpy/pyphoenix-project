# Binding navigation, and one conversion

Written 2026-11-11; updated 2026-12-28 for [layered-spec-plan.md](layered-spec-plan.md). This is
Phase 5 of [layered-spec-plan.md](layered-spec-plan.md) (originally step 4 of
[ddl-next-steps.md](ddl-next-steps.md#4-binding-navigation-and-one-conversion) and steps 5–6 of
[overview.md](overview.md#step-5-binding-graph-navigation)). Nothing here is started.

## Where this starts

This note originally assumed `modflow-devtools#417` (`binding-params`) would merge and `flopy4`
would evaluate inherited `params`/`args` with a demand-driven `param()` resolver (analyzed in
[bindings-as-attribute-grammar.md](bindings-as-attribute-grammar.md), with `flow_model`
explored in [flow-model-param.md](flow-model-param.md)).

[layered-spec-plan.md](layered-spec-plan.md) replaces `params`/`args` with two simpler pieces:

- **Parent-hosted fields (`hosts`) in `formats/mf6_files/`** declare which logical attributes of
  a child component live on the parent's binding row:

  | Binder's `file` field | `hosts` mapping | Child entity |
  |---|---|---|
  | `sim-nam` `exchanges.exgfile` | `{ model1 = "exgmnamea", model2 = "exgmnameb" }` | `Exchange` (all 8 exchanges) |
  | `sim-nam` `solutiongroup` | `{ models = "slnmnames" }` | `Solution` |
  | `model-nam` `packages.fname` | `{ name = "pname" }` | `Package` |
  | `gwt-ssm`, `gwe-ssm` `fileinput.spc6_filename` | `{ flow_package = "pname" }` | `Spc`, `Spca` |
  | `gwf-lak` `tables` | `{ lakeno = "lakeno" }` | `Laktab` |

  `gwf-mvr` and `gwf-gnc` need no parameters and `exg-gwfgwf` needs no copy rules: `Mvr` and
  `Gnc` simply inspect their owner (`Model` or `Exchange`, which already holds `model1`/`model2`).
- **Layer 2 relational rules (`rules/constraints.dl`)** express `flow_model`, `mvr_model`,
  `no_advanced_transport`, `mover_enabled`, role keys (`mover_provider`, `mover_receiver`,
  `bound`, `layer_array_bound`), and `OBS` target/id dispatch uniformly over the simulation graph.

**The flopy4 side waits** for Phases 1–4 of [layered-spec-plan.md](layered-spec-plan.md) to land
in `modflow-devtools` (Parts A and B below). Part C, the `RCHA ↔ RCH` conversion, depends only
on the logical model in `logical/concepts/recharge.toml` and can start independently.

## The goal

Simpler concepts in the specification, and simpler code in flopy4. Where the two conflict, or
where either grows, stop and decide rather than build through it.

**The test of the design:** every parent-hosted attribute (`Exchange.(model1, model2)`,
`Solution.models`, `Package.name`, `Spc.flow_package`) is generated and attached by one uniform
`hosts` mechanism, `LoadContext` reads `Exchange.(model1, model2)` directly, and all
cross-component reference checks (including `flow_model`, `MVR`, `SPC`/`SPCA`, and `OBS`) come
from Layer 2 rules rather than hand-written tree searches in `keys.py`.

## Resolved design questions

The two open questions from the earlier `binding-params` draft settle directly under the layered
specification:

### The SSM row

*Resolved by `hosts`.* Previously, name-file rows (`sim-nam` `exchanges`, `model-nam` `packages`) spread their columns
onto the child as reference fields, whereas SSM's `Fileinput(pname, spc)` forced `keys.py` to
scan the parent (`_binding_package`).

With `hosts = { flow_package = "pname" }` on `gwt-ssm` / `gwe-ssm` `fileinput.spc6_filename`,
SSM's binding row follows the exact same rule as name-file rows: `Spc` and `Spca` carry
`flow_package` directly (attached by the same attach operation used by #226 and #259), and the
SSM writer emits `fileinput`'s `pname` column from `spc.flow_package` (or keeps both synchronized
through the attach hook). No parent scan and no special back-reference path are needed.

### The OBS checks

*Resolved by Layer 2 relational rules.* `keys.py` misses 22 broken OBS copies that MF6 rejects. Because `utl-obs` fell outside PR #417's
`params`, nothing in the DFN declared the check.

Under [layered-spec-plan.md](layered-spec-plan.md), `formats/mf6_files/` keeps each target
package's `[observations]` wire forms (which `utl-obs` needs at parse time), and
`rules/constraints.dl` expresses the full OBS validity checks directly against `owner(obs)`:

- `obstype` is one of the owning component's declared observation types;
- `id` and `id2` match the owning component's valid keys (index, cellid, or boundname when the
  target's `BOUNDNAMES` option is set).

## A: navigation in flopy4

### What there is today

Navigation is spread over several mechanisms, each with its own lookup:

| Where | What | Becomes |
|---|---|---|
| `keys.py` `_unbound` | walks up to the nearest ancestor with references (MVR's `mname`) | Layer 2 `mvr_model(mvr, m)` rule over `owner(mvr)` |
| `keys.py` `_binding_package`, `_ssm_package` | scans the parent for the row holding this file (SPC) | `hosts`-backed `Spc.flow_package` + Layer 2 `apt_paired` rule |
| `keys.py` `_flow_model` | finds exchanges that name the model | Layer 2 `flow_model(tm, fm)` rule (and `Model.flow_model` helper over `sim.exchanges`) |
| `keys.py` `_context`, `_instance`, `_row` | follow a local path `fk` | stay for local FKs; cross-component FKs move to Layer 2 |
| reference fields (`flopy4/spec.py`, #501) | a name-file row's model names, on the child | generated from `hosts` in `formats/mf6_files/` |
| `LoadContext.models`, `_exchange_widths` | an exchange's models, by position `"1"`, `"2"`, inherited by GNC, MVR and OBS when loading | read `Exchange.(model1, model2)` directly (keyed by `"model1"`, `"model2"`) |
| `gwf/mvr.py` | `rule="exchange_models"` on `mname`, `mname1`, `mname2` | Layer 2 `mvr_model` check (no cross-component `fk` in file IDL) |
| `utl/spc.py` | `rule="ssm_package"` on `bndno` | Layer 2 `role_key(fp, "bound", n)` check |
| 6 generated classes | `cellid_(model="1")` and `"2"` | `cellid_(model="model1")` and `"model2"` (regenerated) |

### The design

- **`hosts`-backed attributes are generated uniformly on children.** `Exchange.(model1, model2)`,
  `Solution.models`, `Package.name`, and `Spc.flow_package` all come from `hosts` on the binding
  `file` field in `formats/mf6_files/`, validated against `logical/simulation.toml`. This replaces
  both row-column guessing and the `binding-params` `param()` evaluator.
- **No copy rules and no demand-driven parameter cache.** `Mvr` and `Gnc` simply check whether
  their `parent` is a `Model` or an `Exchange` (which already owns `model1` and `model2`).
- **`Model.flow_model` is a graph view over `Simulation.exchanges`** (matching `flow_model(tm, fm)`
  in `rules/constraints.dl`). No reverse-join DSL or copy rule on `gwt-nam`/`gwe-nam` is needed.
- **The owner is `_parent`.** `Obs.target` is simply its owner (`_parent`).
- **Writers derive `MODELNAMES`** from `isinstance(mvr.parent, Exchange)`, as declared by its
  `layout` option label in `logical/` + `formats/mf6_files/`, so users never set it manually.

### Tasks

- [ ] Regenerate classes from `formats/mf6_files/` + `logical/` (Phases 1–2 of
      [layered-spec-plan.md](layered-spec-plan.md))
- [ ] Generate `hosts`-backed attributes and fold reference fields + SSM `flow_package` into one
      attach operation (shared with #226 and #259)
- [ ] Simplify [LoadContext](../../../../flopy4/mf6/load_context.py) to read `Exchange.(model1, model2)`
      by name (`"model1"`, `"model2"`), removing positional `"1"`/`"2"` widths
- [ ] Verify load-time ordering for `flow_model`: `mfsim.nam` is parsed before child models load,
      so `Exchange.(model1, model2)` is available once `mfsim.nam` finishes; cross-component
      validation of SSM's `pname` runs after the simulation graph is assembled
- [ ] Expose `Model.flow_model` over `Simulation.exchanges` (consistent with `rules/constraints.dl`)
- [ ] Derive `MODELNAMES` in the MVR writer from `owner is Exchange`
- [ ] Delete the ad hoc searches listed in the table above

## B: `keys.py` and Layer 2 validation

- [ ] Evaluate `rules/constraints.dl` (via compiled Python checks for interactive `validate()`
      and/or SQLite export for full-simulation validation), covering:
  - MVR `mname`, `mname1`, `mname2` against `mvr_model(mvr, m)` and `mover_enabled(p)`;
  - SPC `bndno` against `role_key(fp, "bound", n)` (reporting an error when the target lacks
    `bound`, such as RCHA or EVTA);
  - SPCA target against `layer_array_bound` (`RCHA`/`EVTA`);
  - SSM mutual exclusion of `sources` and `fileinput`, `flow_model`, and `no_advanced_transport`;
  - OBS `obstype`, `id`, `id2`, and target `BOUNDNAMES` checks.
- [ ] Rerun validation on the 260 corpus models, the 49 built autotest models, and the 53 + 78
      broken copies from stages 2–3, confirming all 22 previously missed OBS copies are caught.

## C: RCHA ↔ RCH

The overview's step 6. RCHA is common, at 92 packages in 87 models, and `v_rch_rate` has run on
real data, including twri since #545, so there's a test bed.

- Convert through an explicit intermediate: a rate per cell per period.
- Report what can't convert, with the conditions from the overview's "Lenses": `READASARRAYS`
  excludes `SURF_RATE_SPECIFIED`, there's no TAS on DISU, and so on.
- Without `FIXED_CELL`, MF6 moves recharge to the highest active cell at run time, so a static
  conversion is exact only with `FIXED_CELL`, or where the top cell is always active. Say which,
  per model.
- **Done when** each RCHA model in the corpus converts to RCH and back, or reports why not, and
  converted models run in `mf6` with matching budgets.
- If that's clean, EVT ↔ EVTA and CHD ↔ CHDG follow. CHD ↔ CHDG renumbers entries, so MVR and SPC
  rows referring to them must follow, which is where it meets part A.

twri is already a known case: 15 of its 225 recharge cells are CHD cells, where MF6 applies no
recharge, and `v_rch_rate` reports the rate as written.

## Measures

Count before and after, in flopy4:

- lookups that search for a binding (functions, not lines);
- lines in `keys.py`, `load_context.py` and the reference-field code;
- mechanisms that know an exchange has two models (today: reference fields, `LoadContext`,
  `keys.py`, generated `"1"`/`"2"`).

## Fails if

- `flopy4` still needs package-specific binding searches outside `hosts` and Layer 2 relational
  rules.
- `flopy4` ends up with more navigation and validation code than it started with.
- The OBS checks need a construct used only by OBS outside `[observations]` + `rules/constraints.dl`.

Then the layered design has a gap that goes back to `modflow-devtools` before adding workarounds.

## Predictions, written before looking

- Every parameter resolves through `param()`. The SSM row is the only awkward part, and ends up
  as a scan kept inside the resolver.
- `LoadContext.models` folds in easily, and is the biggest simplification, since loading is
  where positions `"1"` and `"2"` leak furthest.
- The OBS type check needs nothing new in the DFN. The id checks need the target's row keys by
  arm, which the `[observations]` tables already imply.
- The SPC role error finds nothing in the corpus, which has no SPC, and only the 49 built models
  test it.
- RCHA → RCH is clean on most of the corpus, with `FIXED_CELL` absent as the main partiality.

Added after mapping bindings onto attribute grammars
([bindings-as-attribute-grammar.md](bindings-as-attribute-grammar.md)), still before looking:

- `param()` needs no cache. Resolving every parameter in the largest built model takes well under a
  millisecond each.
- Loading resolves every parameter in one pass, top down, and `flow_model` is the one exception:
  checking SSM's `pname` at load time needs the exchanges, so it runs after the simulation is
  built, or not at load time at all.
- `Model.exchanges` is the only collection needed. `flow_model` is a one-line lookup in it.
- The SSM row settles as a back-reference, and name-file reference fields become a special case of
  it, not the other way round. This
  revises the first prediction above, which said a scan.
