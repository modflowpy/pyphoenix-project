# After the DDL export: next steps

Written 2026-11-05, when [ddl-export.md](ddl-export.md) finished. Results are in the slice's
README (devtools' `ddl-slice` branch, local only).

> **Update (2026-12-28):** After prototyping Step 3 (`binding-params`, devtools #417) and drafting
> [flow-model-param.md](flow-model-param.md), we pivoted from extending per-file DFNs with
> attribute-grammar parameters to the three-layer architecture in
> [layered-spec-plan.md](layered-spec-plan.md) (**logical schema**, **Datalog relational rules**,
> and **lean encoding IDLs with `hosts`**). The remaining open steps below (Steps 4–8) are folded
> into Phases 0–6 of [layered-spec-plan.md](layered-spec-plan.md).

## Where this leaves us

**A relational model is the right way to think about MF6's constraints, and a good way to
check them, but raw SQL is too verbose to be the specification.**

- **The model holds.** Union records are sparse tables, SPC vs. SPCA is a key domain, and each
  period regime in the slice is one SQL view. The rules reject no valid model in 260 corpus models
  and 49 built ones, and agree with MF6 on 128 of 131 changed or baseline copies.
- **It finds things.** Three MF6 memory or input bugs, two flopy4 load bugs, an invalid corpus
  model and DFN errors. `keys.py` never caught anything the rules missed.
- **The text is large.** About 1,900 lines for roughly 30 of 145 components, keeping only
  what the rules read. Much of the 62% declared share comes from copying a dimension into each
  child row, which the DFN says in one line.
- **SQL views can fail silently.** A bad join reports "clean", and did twice in stage 3. The same
  case mistake in a foreign key was reported at once.
- **It strains on** arrays (64 million rows on Biscayne), geometry and run-time state.

So the updated architecture ([layered-spec-plan.md](layered-spec-plan.md); see also
[factoring.md](factoring.md)) separates three layers in `modflow-devtools`: a declarative
**logical schema** (`logical/`), a compact typed **Datalog relational rule set**
(`rules/constraints.dl`) that eliminates silent SQL join failures and compiles to SQLite views or
Python checks, and **lean encoding IDLs** (`formats/mf6_files/`, `formats/mf6_memory/`,
`formats/mf6_netcdf/`). SQL remains a compiled checking target and test harness, not hand-authored
source.

**What we still need to verify:** generating SQLite DDL + views from `logical/` + `rules/`
(Phase 4 of [layered-spec-plan.md](layered-spec-plan.md)), and running the generated rules on
unseen models (`modflow6-examples` and held-out MF6 autotests). The earlier rules were corrected
after seeing failures, so "no false alarms" is still in-sample.

## Picking this up

- **The active phased plan:** [layered-spec-plan.md](layered-spec-plan.md) (Phases 0–6).
- **The slice, and how to run it:** [ddl-export.md's "Picking this up"](ddl-export.md#picking-this-up).
- **Open PRs and worktrees:**

  | PR | Branch | Worktree | Status |
  |---|---|---|---|
  | devtools #417 (draft) | `binding-params` | `modflow-devtools-binding-params` | **Parked / superseded** by [layered-spec-plan.md](layered-spec-plan.md) |

  Every step 2 PR had merged by 2026-11-13, and their worktrees were removed on 2026-11-16. The
  branches remain in the local repos.

- **Next steps:** Start at Phase 0 of [layered-spec-plan.md](layered-spec-plan.md) (settle the
  boundary contract, park #417) before building `logical/`, slimming `formats/mf6_files/` with
  `hosts`, and compiling `rules/constraints.dl` to SQLite/Python. Step 4's `flopy4` work
  ([binding-navigation.md](binding-navigation.md)) now targets Phase 5 of the layered plan rather
  than #417.
- **MF6 tests:** the pixi environment that was used lived in a removed worktree. In a new MF6
  worktree, run `pixi install` (MF6 has a `pixi.toml`) and use
  `.pixi/envs/default/bin/{python,ruff,fprettify}`. Run the touched test files from `autotest/`,
  not the whole suite. New tests use `TestFramework`, like `test_gwf_obs_conn.py`. `conftest`
  needs `bin/mf5to6`.
- **MF6 PRs:** release notes go in `doc/ReleaseNotes/items/*.toml`, written for users.

## Steps

In order. 1 and 2 are small, don't depend on anything, and are mostly done. 3 and 4 are what development needs
next. 5 and 6 tell us whether to trust the slice, and 7 tests the DDL proposal.

### 1. Fix the loader bug (flopy4)

Fixed in #545, with a warning when the trim drops text
([archive/trailing-text-load-fix.md](../archive/trailing-text-load-fix.md)).

- [x] Apply the fix and the test
- [x] Rerun `test021_twri` through the slice, since its recharge has been missing from the
  export. Done 2026-11-11: the recharge is there (225 values of `3e-08`), no rule fires, and it
  matches MF6's budget once the 15 CHD cells are left out. See the slice README
- [x] Warn when the trim removes text
- [ ] Decide on text between blocks. It now raises, where MF6 skips it

### 2. Report what we found to its owners

Done: everything filed had merged by 2026-11-13. The one item left, OBS ids in `keys.py`,
belongs to step 4. The write-ups for merged fixes are archived: the MF6 ones in the MF6
checkout's `archive/`, the DFN ones in the devtools checkout's `archive/`.

- [x] **MF6:** GNC `numgnc` (#3122), SPC `maxbound` (#3117) and the boundname overrun (#3127), merged
  2026-11-10. #3127 also covers CSUB and UZF, and fixes the file name in LAK and UZF errors
- [x] **DFN, before parameters:**
  - [x] Boundname needs `BOUNDNAMES` (devtools #410), with the `dfnspec.md` paragraph on `when` for
    observations
  - [x] `angledata`'s `when` (devtools #409). MAW's `connection_status` `icon` key stays parked until MF6
    brings `CONNECTION_STATUS` back (`archive/maw-dfn-fixes.md`, part 3)
  - [x] OC's and IST's print format (MF6 #3129, devtools #414, flopy4 #549)
  - [x] DISU's `IDOMAIN` description in `gwf-`, `gwt-` and `gwe-disu.dfn`: MF6 #3135, merged
    2026-11-12
- [x] **flopy4:** regenerate against devtools #410: #550, merged 2026-11-11. The seven grid packages lose their
  `string` form, `item.py`'s fallback guess now rejects a boundname where no form takes one, and
  `pixi.lock` moves devtools to `8b11d69`
- [x] **flopy4:** `generate-classes` read a June cache of MF6 `develop`'s DFNs instead of refetching:
  #551, merged 2026-11-11
- [x] **MF6:** `olf-dis2d.dfn` and `olf-disv2d.dfn` describe IDOMAIN -1 as "vertical pass through",
  which can't apply to a 2D grid. MF6 treats -1 as 0 there: MF6 #3136, merged 2026-11-13
- [x] **MF6:** check LAK's and MAW's observation connection numbers against the feature: MF6 #3137,
  merged 2026-11-12. It changes `test_gwt_lkt02` and `lkt03`, which relied on the bug. Its test,
  `test_gwf_obs_conn.py`, uses the `TestFramework`. Models outside `autotest/` weren't checked
- [x] **DFN:** drop `dfnspec.md`'s note that those keys are stricter than MF6: devtools #416, merged
  2026-11-11 (`5fa68641`), ahead of MF6 #3137, which has merged since, so `dfnspec.md` and MF6 agree
- [x] **MF6:** `rp_obs_budterm` (`tsp-apt.f90`) used `idx` uninitialised when a feature has no
  rows in the observed budget term, and the APT observation checks let an ID of 0 through, so
  `concentration 0` ran and read out of bounds: MF6 #3139, merged 2026-11-13. FLOW-JA-FACE with a 0 already
  errored, and only its message changes. Test: `test_gwt_apt_obs_id.py`
- [x] **flopy4:** the OC load bug (#549, [archive](../archive/oc-format-load-bug.md))
- [ ] **flopy4:** `keys.py` doesn't check OBS ids at all, and stayed silent on 22 broken copies
  that MF6 rejects. This belongs with binding navigation (step 4)

### 3. The parameter syntax sketch

*Completed; superseded by [layered-spec-plan.md](layered-spec-plan.md).* Prototyped in
[parameter-sketch.md](parameter-sketch.md) and `modflow-devtools#417`
(`binding-params`), then evaluated against the full simulation graph and superseded by
[layered-spec-plan.md](layered-spec-plan.md).

- [x] Prototype call-site `params`/`args` on devtools' `binding-params` branch and open draft PR
      devtools #417 (`5f4a3c19`, later updated to `15a590c3`)
- [x] Evaluate #417 and [flow-model-param.md](flow-model-param.md) against the full domain model:
      concluded that tree-based parameter passing over-complicates the file IDL for 5 binding sites
      while leaving `flow_model`, `no_advanced_transport`, `mover_enabled`, and `utl-obs` outside
      the mechanism
- [ ] Park/close devtools #417 (Phase 0 of [layered-spec-plan.md](layered-spec-plan.md))

### 4. Binding navigation, and one conversion

*Moved to Phase 5 of [layered-spec-plan.md](layered-spec-plan.md).* Updated in
[binding-navigation.md](binding-navigation.md) to build on Phases 1–4 of
[layered-spec-plan.md](layered-spec-plan.md) (`hosts`-backed attributes on `Exchange`, `Solution`,
`Package`, and `Spc`/`Spca`, plus Layer 2 relational rules for cross-component keys and the 22
missed `OBS` checks) instead of devtools #417 and [flow-model-param.md](flow-model-param.md).

Two notes from the export still apply:

- `keys.py` missed 22 broken OBS copies; Layer 2 relational rules over `[observations]` cover
  them cleanly.
- RCHA is much more common than the plan thought, at 92 packages in 87 models, and
  `v_rch_rate` has now run on real data, so RCHA ↔ RCH has a test bed. Its static part stops at
  `FIXED_CELL`: without it, MF6 moves recharge to the highest active cell at run time.

### 5. Run the rules on models they haven't seen

*Moved to Phase 4 of [layered-spec-plan.md](layered-spec-plan.md).* The missing number — now the
exit gate for Phase 4. Freeze `logical/`, `rules/constraints.dl`, the
generated SQLite schema/views, and the exporter at a commit, and don't touch them until the first
run is sorted.

- **Models:** `modflow6-examples` (7 built, 76 scripts), and MF6's autotests beyond the 23
  modules already used (457 in all). Prefer those with components the slice models but the
  corpus lacks. Others only count as far as their package rows.
- **How:** `export/build_autotest_models.py` and `run.py`. Run `mf6` on each first, and only
  valid models count.
- **Report:** models run, and how many rule hits on valid models, sorted by the table in
  `ddl-export.md`. Do that before fixing anything.

**Fails if** more than 2% of valid models are wrongly rejected by a rule, or more than one rule
is wrong. Stage 2 and 3's first runs found about four rules too strict, on about 300 models.

**Predictions, written before looking:** a rule or two is too strict, most likely on OBS types
the 6.7.0 catalog lacks, or on SPC. There are one or two exporter bugs in input forms not yet
seen. No new sum type.

### 6. Stop views failing silently

*Moved to Phase 4 of [layered-spec-plan.md](layered-spec-plan.md).* Two silent failures in one
stage is too many to leave to care. In Phase 4, type-checking `rules/constraints.dl`
against `logical/` tables and columns catches typo'd joins before compilation; the SQLite
compiler also applies these safeguards:

- [ ] Emit `COLLATE NOCASE` on every generated model and package name column, so the whole class
  of case mistake disappears
- [ ] Test every generated `r_*` and `w_*` SQL view on a real model's data, not only on the
  fixture. A view with no broken copy that fires it gets reported
- [ ] Report a view that has rows to apply to, and whose join finds none

**Done when** the report lists each view as fired on real data, or as untested, with a reason.

### 7. Try generating one package's DDL from its DFN

*Moved to Phase 4 of [layered-spec-plan.md](layered-spec-plan.md).* Replaces the earlier "one
package from its DFN" spike with compiling `logical/` (entity graph, roles,
period persistence, and `concepts/` overrides) plus `rules/constraints.dl` into SQLite DDL and
views, starting with **WEL** and **MAW** and scaling across the slice.

- Generate the tables, keys, CHECKs, propagated columns, and SQL views.
- Run `test_slice.py`'s rule tests against the generated DDL and views.
- Count constraints generated cleanly versus constraints that still need hand-written checks.

**Fails if** compiling `rules/constraints.dl` requires a general-purpose expression language, or
more than a quarter of declared constraints still have to be written by hand.

### 8. Post

*Moved to Phase 6 of [layered-spec-plan.md](layered-spec-plan.md).* There's an earlier draft,
`discussion-relational-results.md` in the main checkout, which predates the layered plan.

- [ ] Update the draft with the layered specification design and empirical results
- [ ] Push any referenced branch if the post links to it
- [ ] Post the summary to [discussion #287](https://github.com/modflowpy/pyphoenix-project/discussions/287)

## Not doing, unless something changes

- **The rest of the slice.** 22 audited rules are unmodelled, mostly on components outside the
  slice. Covering all 145 components by hand is the opposite of the proposal.
- **The grid array regime.** It's H2b's last open case, and worth doing only if step 7 needs it:
  the exporter records only a `package` row for CHDG and WELG.
- **Array storage.** A row per value is wrong at Biscayne's size, but nothing needs a decision
  until a connector does.
- **A database connector.** See [ddl-export.md](ddl-export.md#where-this-could-lead). It needs
  a lossless schema, which also depends on step 7.
- **Merging the slice.** It stays research. If step 7 works, what's kept is the generator and the
  harness, and not the hand-written DDL.

## What would change the conclusion

- **Toward SQL as the spec:** generating fails (step 7), and a richer DFN looks worse than the DDL
  it would replace.
- **Away from relational checks altogether:** the rules do badly on unseen models (step 5), and
  fixing them means reading the Fortran for each one. That would show a hand-kept rule set can't
  stay honest, whatever its language.
- **Away from generating:** so few packages share a shape that the generator is mostly special
  cases.
