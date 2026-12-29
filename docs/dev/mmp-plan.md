# Road to MMP

This document sequences the remaining work between the current `develop`
branch and the Minimum Marketable Product (MMP) milestone, along with the steps
that follow. It serves as a concise index linking to the detailed plans under
`docs/dev/plans/`; update the status column here as work lands. Every active
and archived design note is indexed in [plans/README.md](plans/README.md).

Last status refresh: 2026-12-28 (after `#580`–`#595`, `upstream/develop` `9fc11be7a`).

## Release strategy

Decided 2026-11-03.

| Stage | Released from | Installed via | Gate |
| --- | --- | --- | --- |
| Alphas | This repository | `pip install` from GitHub | As needed |
| Betas (MMP is the final beta) | This repository | `pip install` from GitHub | First beta: open (below); MMP: [MMP gate](#mmp-gate) |
| Release candidates (`flopy==4.0.0rcN`) | `flopy`'s `4.x` branch | PyPI, conda-forge | Integration plan: "Before the first release candidate" |
| GA | `flopy` (final release candidate) | PyPI, conda-forge | Integration plan: "Before GA" |

Why we reach MMP in this repository before integrating into `flopy`:

- **GitHub installs avoid blocking on packaging work.** PyPI rejects git
  dependencies, whereas `pip install git+...` accepts them. Releasing
  `modflow-devtools`, updating `xugrid` bounds, and Python 3.14 support gate
  the release candidates rather than MMP.
- **Testers can run both engines side by side.** Because `flopy4` and `flopy`
  are separate packages, testers can compare them on their own models in a
  single environment.
- **Feedback iterates quickly.** Beta fixes can land at this repository's pace
  without waiting on `flopy`'s review and CI cadence.
- **The `4.x` branch stays short-lived.** Cutting `4.x` after MMP feedback
  settles the API keeps beta churn out of the main `flopy` repository.

The trade-offs: integration issues (shared-code protocols and Tier A tests
against both engines) surface after MMP rather than before, and testers update
`import flopy4` to `import flopy` at the release candidates (a mechanical
rename documented in [`migrating.md`](../migrating.md)). The integration plan
rates the code move as low risk, while engine behavior is already exercised
during the beta releases.

**Open: pre-release version numbers.** `flopy4` is currently at `0.0.1.dev0`.
Versioning pre-releases as `4.0.0aN` / `4.0.0bN` aligns with `flopy==4.0.0`
and avoids an awkward jump from `0.x`.

**Open: first-beta gate.** MMP is the final beta, so the first beta precedes
it, but no explicit gate has been defined for starting betas.

## Scope of MMP

Per [`map.md`](map.md), MMP covers all core and most peripheral functionality,
released as a beta to a wider test audience at USGS and Deltares. It includes
rough feature parity with 3.x, incorporating user-testing feedback, adapted 3.x
documentation and examples, comprehensive testing, and finalized maintenance,
release, and MODFLOW 6 version support plans.

SRS requirements targeted for MMP (plus the remaining MVP requirement):

| Req | MoSCoW | Status (2026-12-28) | Remaining |
| --- | --- | --- | --- |
| FUNC-7 round-trip with identical results (MVP) | C | Partial. Load/write/reload round-trip tests pass on the registry (`test/mf6/test_mf6_io_roundtrip.py`) and MF6 autotest run-and-compare CI landed (`#560`, `#578`). FloPy 3/4 cross-engine equivalence (Tier E) remains. | Track A |
| FUNC-8 larger-than-memory models | M | Mostly implemented (`#580`–`#591`): streaming writes across formats, lazy load for external arrays and lists, `grid_to_list`, and the large-models guide have landed. Full 133M-cell CONUS target run and construction-peak profiling remain. | Track C, [`out-of-core.md`](plans/xarray/out-of-core.md) |
| FUNC-18 lazy input everywhere | M | Implemented for griddata, period arrays, and lists (`#580`, `#587`, `#589`); lazy `dense()` remains. | Track C |
| FUNC-19 lazy load, unchanged write-through | M | Implemented for external arrays (`#582`) and external lists (`#587`, `#590`, `#591`). | Track C (remaining edge cases / target validation) |
| FUNC-20 optional faster text formatter | S | Implemented via optional PyArrow formatter (`#581`). | Done |
| NFR-8 memory bounded by chunk size | M | Implemented and covered by streaming peak-memory tests (`#580`, `#581`, `#585`). | Validate on full CONUS target |
| NFR-9 identical results across array types/chunking | M | Covered by unit tests (`#580`, `#589`); corpus-wide Tier E check remains. | Track A / Track C |
| NFR-10 writes protect lazy source files | M | Implemented with source fingerprinting and non-destructive write fallback (`#582`, `#587`). | Done |
| FUNC-10 wide range of MF6 versions | S | Mostly done (`flopy4 mf6 sync`, [`mf6-versions.md`](../mf6-versions.md)); currently tested against the latest release and MF6 `develop` only. | Decide whether "wide range" requires a matrix of older releases |
| FUNC-11 spatial and temporal units | C | Not audited. Grid adapters carry length units. | Audit, or defer past MMP (Could-have) |
| FUNC-14 reproduce the spec | S | Partial. `_contract.py` records the DFN commit; `#299` open. | Track B |
| NFR-1 public vs. internal API in docs | M | Not done. No API reference in the docs yet. | Track D |
| NFR-6 documented, type-hinted public API | S | In progress (`AGENTS.md` and Ruff docstring checks added in `#593`; API reference still missing). | Track D |
| NFR-7 consolidated entry points | S | Partial. `#342` (unified output loading) and `#232` open. | Track B |

The GitHub MMP milestone has 24 open issues, several of which are open design
questions (`#229`, `#240`, `#258`, `#259`, `#436`, `#523`) that belong in
Track B or can move past MMP. Triage the milestone early so it stays aligned
with this document.

## MMP gate

- [ ] Tier E (equivalence harness) passes on the registry corpus, with any
  accepted gaps documented (satisfies FUNC-7).
- [x] Load/write round-trip tests pass over the registry corpus (`test/mf6/test_mf6_io_roundtrip.py`; MF6 autotest run-and-compare CI in `#560`, `#578`).
- [x] Bare-list `stress_period_data` bug fixed (`#557`).
- [ ] User-facing API decisions in Track B finalized and implemented before
  testers write code against them.
- [ ] Datetime period keys (`#518`) implemented or explicitly deferred.
- [ ] FUNC-8 133M-cell CONUS target model created, written, and reloaded within
  a bounded memory limit, completing [`out-of-core.md`](plans/xarray/out-of-core.md).
- [ ] API reference added to the docs with public vs. internal APIs clearly
  marked (NFR-1, NFR-6).
- [ ] Concepts and developer glossary pages (`#217`, [`concepts.md`](../concepts.md),
  [`glossary.md`](glossary.md)) published, and [`migrating.md`](../migrating.md)
  updated for the compat layer.
- [ ] Migration scoreboard running against MF6 autotests and examples so the
  release notes can report how much FloPy 3 code runs with import/class-name
  changes alone and how much passes after `flopy4 migrate`.
- [ ] GitHub install verified on Windows, Linux, and macOS (SYS-2), with the
  install command documented.
- [ ] MMP milestone triaged: every open issue fixed, decided, or moved.

## Tracks

All tracks run in parallel. The table lists what each track must deliver by
MMP; post-MMP work is summarized under [After MMP](#after-mmp).

| Track | Scope | Required by MMP | Details |
| --- | --- | --- | --- |
| **A. Engine correctness** | Tier E equivalence harness (FloPy 3 vs. FloPy 4 runs and normalized input diffs over the registry corpus); resulting bug fixes. (Bare-list bug `#557`, registry load/write/reload round trips, and MF6 autotest round-trip CI `#560`/`#578` are done.) | All | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) ("Tests"), [`test.md`](test.md). **Longest and least predictable; start first.** |
| **B. API decisions** | `output.head` (I3); `get_package`/`modelgrid` on `Model`; `name` vs. `sim_name`; accessor naming and `flatten()`/`node`; field naming (`name` vs. `longname`, `#258`); parent/child init (`#259`); unified output loading (`#342`); data-shape questions decided under the layout/logical rule: STO types (`#229`), UZF placeholders (`#523`), SFR `connectiondata` (`#345`), packages without a grid (`#226`) | Decided and implemented | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) ("Open questions"); [`overview.md`](plans/xarray/overview.md) ("Open questions"); [`layout-logical-decisions.md`](plans/dfn-spec/layout-logical-decisions.md) |
| **C. Data and xarray** | Datetime period keys (`#518`, `#226`); lossless `to_xarray`/`from_xarray` and lazy `dense()` (export phase 1–2), including an Options section in the representation spec and opt-in views for runtime derivations (`AUXMULTNAME`, TAS); remaining FUNC-8 validation (construction peak, CONUS target). (`#538` constants in `to_dataarray`, `#544` `simplify-converter`, and `#577` multi-layer `to_xarray` are done.) | `#518`, export phase 1–2, and FUNC-8 target validation | [`export.md`](plans/xarray/export.md), [`datetime-periods.md`](plans/xarray/datetime-periods.md), [`representation.md`](plans/xarray/representation.md), [`layout-logical-decisions.md`](plans/dfn-spec/layout-logical-decisions.md) ("Track C"), [`out-of-core.md`](plans/xarray/out-of-core.md) |
| **D. Docs** | API reference; concepts and glossary (`#217`); adapted 3.x examples; [`migrating.md`](../migrating.md) for compat; SDD update after export phase 1 | All | [`map.md`](map.md), [`srs.md`](srs.md), [`sdd.md`](sdd.md) |
| **E. Migration** | Classify every FloPy 3 difference (accept, deprecate, break); runtime aliases in `flopy4` (positional parent, `register_ims_package`, `write_simulation`, `get_package`, `modelgrid`, `*_filerecord`, etc.); shared `Legacy` table; `flopy4 migrate` codemod; corpus scoreboard over MF6 autotests and examples. Generated `ModflowXxx` class names stay in `flopy` 4.x's compat layer | Classification, aliases, and scoreboard; codemod if time allows | [`aliases-and-codemod.md`](plans/integration/aliases-and-codemod.md); [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) ("The compat layer") |
| **F. 3.x prep** (`flopy` `develop`) | 3.x items 1–5: extract utilities out of `flopy/mf6`, define shared-code protocol, upstream patches, deprecations, forward-compatible keywords | Nothing required for MMP; items 1–2 before cutting `4.x` | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) ("3.x work") |
| **G. Packaging** | `modflow-devtools` release; drop git dependency; `xugrid` version range; Python 3.14 and 3.11 support floor; NumPy floor; lazy `xugrid` import | Nothing required for GitHub installs; all by first release candidate | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) (Phase 0 item 3); [`overview.md`](plans/xarray/overview.md) (lazy `xugrid`) |

Tracks F and G do not block MMP, but starting them early is worthwhile: each
piece is small, independently releasable, and controls how quickly release
candidates can follow MMP.

### Dependencies between tracks

- Track A's equivalence harness will uncover engine bugs whose fixes may touch
  Track C (period data and arrays). Keep Track C changes scoped until the
  harness is running.
- `#226` (packages without a grid), `#259` (parent/child initialization), and
  `#287`'s `hosts`-based navigation (`Exchange.(model1, model2)`, `Spc.flow_package`,
  `Model.flow_model`, see [`layered-spec-plan.md`](plans/dfn-spec/layered-spec-plan.md) Phase 5)
  all depend on the same attach operation and should be designed together so
  the relationship is not maintained in two places.
- Track A's two comparisons check different properties: round-trip (FUNC-7)
  preserves file layout as given, whereas the FloPy 3 / FloPy 4 comparison is
  logical, normalized by option labels
  ([`layout-logical-decisions.md`](plans/dfn-spec/layout-logical-decisions.md), "Track A").
- Track E's aliases and codemod rules depend on Track B's naming decisions
  (including default file naming) to avoid regenerating them later.
- Track D's API reference waits on Track B, and the SDD update waits on export
  phase 1 (Track C).
- Random-chunk equivalence testing for out-of-core data builds on Track A's Tier
  E harness.
- Export phase 2's `dense()` should be built lazy from the start, aligned with
  the out-of-core layer (`flopy4.mf6.lazy`).

### Sequencing alongside the layered spec rethink

Phases 0–4 of [`layered-spec-plan.md`](plans/dfn-spec/layered-spec-plan.md)
happen in `modflow-devtools` and are off the MMP gate. While that work runs:

- **Proceed in parallel (recommended order):**
  1. **Track A:** Tier E equivalence harness (FloPy 3 vs. FloPy 4 runs and
     normalized input diffs over the registry corpus). Normalization uses the
     option labels already in
     [`option-classification.md`](plans/dfn-spec/option-classification.md).
  2. **Track B (non-attach):** settle `output.head` (I3), default filenames,
     `get_package`/`get_model`/`modelgrid`, accessor and `flatten()`/`node`
     naming, `#258`, `#342`, and `#282`/`#367`; decide whether to post `#287`
     and close `#229`, `#523`, `#345`.
  3. **Track C:** datetime period keys and `create_tdis` (`#518`, time half of
     `#226`), lossless `to_xarray`/`from_xarray` and lazy `dense()` (export
     phase 1–2 plus the Options section of `representation.md`), and FUNC-8
     construction-peak profiling and CONUS validation.
  4. **Track E:** keyword classification table in `migrating.md`, handwritten
     runtime aliases after Track B naming settles, and the MF6 autotest
     scoreboard. (Defer generated `_legacy_table.py` if avoiding codegen churn
     before Phase 5.)
  5. **Track F (`flopy` `develop`):** 3.x prep items 1–5.
  6. **Track D and self-contained cleanups:** concepts/glossary (`#217`),
     publishing developer notes ([`dev-docs.md`](plans/maintenance/dev-docs.md)),
     API reference (after Track B), reader/grid/dis mixin deduplication
     ([`simplification-survey.md`](plans/maintenance/simplification-survey.md)
     items 2, 3, 7), and lazy `xugrid`.
- **Wait on `modflow-devtools` Phases 1–4:**
  - Phase 5 of [`layered-spec-plan.md`](plans/dfn-spec/layered-spec-plan.md)
    (`hosts`-backed navigation, `LoadContext` cleanup, Layer 2 validation
    including the 22 OBS checks, derived `MODELNAMES`, class-constant variant
    flags).
  - The shared attach operation for `#226` (packages without a grid) and
    `#259` (parent/child init).
  - Codegen-heavy changes: [`constructor-stubs.md`](plans/components/constructor-stubs.md),
    [`user-dir-classes.md`](plans/components/user-dir-classes.md),
    `build_component_spec` refactoring, and rebuilding the parked typed loader.
  - `modflow-devtools` 2.0 release (Track G). It gates `flopy==4.0.0rc1` on
    PyPI, not MMP betas from GitHub; finish at least Phases 1–2 before cutting
    2.0.
- **Post-MMP / defer:** `RCH <-> RCHA` and `WEL <-> WELG` conversions,
  list-to-grid conversion, `Item`/`Record` unification
  ([`record-unify.md`](plans/lists/record-unify.md)), xarray package
  extraction, vector export, and `modflowapi` integration.

### Critical path

The primary critical path is: **equivalence harness → engine fixes → Tier E passes → MMP**.
The remaining tracks should finish within that window; if another track begins
to hold up the gate, shift capacity to it.

For FUNC-8, the core streaming-write, lazy-load, and lazy-list stack (`#580`–`#591`)
is already in `develop`. The remaining risk is verifying the 133M-cell CONUS
target model end-to-end (including construction peak memory in
[`out-of-core.md`](plans/xarray/out-of-core.md) phase 0).

## After MMP

From [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md), Phases 2 and 3:

1. Address MMP tester feedback and decide I2 (compat data access), informed by
   scoreboard numbers and feedback.
2. Cut the `4.x` branch once the API has settled and the "Before cutting `4.x`"
   checklist in the integration plan is complete.
3. Move the old engine to the legacy path, integrate `flopy4` as `flopy.mf6`,
   and run test Tiers A–E in `flopy`.
4. Publish release candidates (`flopy==4.0.0rcN`) to PyPI and conda-forge.
5. Release GA, then maintain 3.x for a defined window.

## Open decisions

Collected from the linked plans, ordered by when each decision is needed. I1–I7
refer to open questions in [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md):

| Decision | Needed by | Reference |
| --- | --- | --- |
| Pre-release version numbers (`4.0.0bN`?) | First alpha | This document |
| Gate for starting betas | First beta | This document |
| `output.head`: which side renames (I3) | MMP | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) |
| Remaining Track B API questions | MMP | Track B |
| `attrs` vs. `pydantic` (`#282`, `#367`) | MMP (possibly deferred to GA) | [`pydantic-object-model-plan.md`](pydantic-object-model-plan.md) |
| Layout/logical rule and related issues (`#226`, `#229`, `#259`, `#345`, `#523`) | MMP (early, since other Track B data decisions follow from it) | [`layout-logical-decisions.md`](plans/dfn-spec/layout-logical-decisions.md) |
| Post `#287` before finalizing layout/logical decisions so Deltares can weigh in? | Before layout/logical rule | [`layout-logical-decisions.md`](plans/dfn-spec/layout-logical-decisions.md) |
| Default file names (`m.chd` vs. `m.chd0.chd`) | Part 1 aliases (decide early; affects `flopy4`'s own tests) | [`aliases-and-codemod.md`](plans/integration/aliases-and-codemod.md) |
| FUNC-10 version matrix; FUNC-11 in or out of MMP | MMP | [`srs.md`](srs.md) |
| Compat data access (I2) | `4.x` cut | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) |
| Legacy engine retention and namespace (I1) | `4.x` cut | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) |
| Top-level module placement (I6) | `4.x` cut | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md), [`overview.md`](plans/xarray/overview.md) |
| NumPy floor and Python version range (I5) | First release candidate | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) |
| Forward-compatible 3.x keywords (I4) | 3.x prep item 5 | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) |
| 3.x support window (I7) | GA | [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md) |
