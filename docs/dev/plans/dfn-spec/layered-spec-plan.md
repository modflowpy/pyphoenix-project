# A layered MODFLOW 6 specification: logical schema, relational rules, and encoding IDLs

Written 2026-12-28. The active plan for restructuring the MODFLOW 6 specification in
`modflow-devtools` into three orthogonal layers—a **logical schema**, a **relational constraint
layer**, and **encoding IDLs** (for input files, runtime memory, and NetCDF)—replacing the
tree-based parameter-passing approach prototyped in `modflow-devtools#417`.

Builds on [overview.md](overview.md), [factoring.md](factoring.md),
[option-classification.md](option-classification.md), [constraint-audit.md](constraint-audit.md),
[ddl-next-steps.md](ddl-next-steps.md), [binding-navigation.md](binding-navigation.md), and
[../xarray/representation.md](../xarray/representation.md). Terminology follows the
[Developer glossary](../../glossary.md).

## Why rethink `modflow-devtools#417`

To get the `flopy4` prototype working, `modflow-devtools` accreted specification machinery in one
monolithic per-file DFN schema (`schema.py` is 2,836 lines and `dfnspec.md` is 1,332 lines on
PR #417). PR #417 (`refactor(dfns): better representation for component relations`) is a local
improvement over what preceded it—replacing positional `"1"`/`"2"` strings, ancestor-walking
lookups (`_unbound` in `flopy4/mf6/keys.py`), and two named rules (`exchange_models`,
`ssm_package`) with caller-supplied `args` and declared `params`—and
[bindings-as-attribute-grammar.md](bindings-as-attribute-grammar.md) accurately identifies that
machinery as an attribute grammar.

Stepping back, however, PR #417 is a local optimum that exposes two structural conflations:

### 1. Solving a graph problem with a tree formalism

An attribute grammar (Knuth inherited attributes plus copy rules) fits a language whose primary
structure is an arbitrarily deep syntax tree with lexical scoping and shadowing. A MODFLOW 6
simulation is neither deep nor recursive: it is a small, fixed-depth (at most 3 levels) **typed
graph** (`Simulation`, `TDIS`, `Model`, `Exchange`, `Solution`, `Package`, `Utility`).

Forcing non-tree graph edges down the file-inclusion spanning tree creates disproportionate
machinery for very small coverage:

- `File.args` is used at **only 5 binding sites across 4 files** (`sim-nam`, `exg-gwfgwf` ×2,
  `gwt-ssm`, `gwe-ssm`), and 2 of those 5 are boilerplate copy rules forwarding `model1`/`model2`
  from `exg-gwfgwf` to `gwf-gnc` and `gwf-mvr`.
- Supporting those 5 sites adds `Component.params`, `File.args`, `ForeignKey.param` (expanding
  `ForeignKey` into a 5-field union of `path | scope | key | rule | param`), `when` over
  parameters, and parameter-named `CellID.model`.
- Even with that machinery:
  - `RULES` only shrinks from 4 to 3 (`flow_model`, `no_advanced_transport`, `mover_enabled`).
  - `utl-obs`—whose 22 missed checks were a key motivator in
    [parameter-sketch.md](parameter-sketch.md)—falls outside `params` and keeps its own
    `[observations]` dispatch mechanism.
  - `utl-spca` hardcodes `type = ["gwf-rcha", "gwf-evta"]` rather than matching a key domain.
  - Bringing `flow_model` into the same scheme ([flow-model-param.md](flow-model-param.md))
    immediately requires a reverse-join query DSL inside `File.args` (`{from, component, take}`),
    a sixth `ForeignKey` combination (`{path, param}`), and copy rules on `gwt-nam`/`gwe-nam` even
    though neither model name file uses `flow_model`.
- Across the whole DFN schema, seven overlapping mechanisms now handle scoping and references:
  1. `parent` + `File.component` + `File.component_ftype` (containment tree);
  2. `dims.scope` (`component | model | simulation`, ambient inheritance);
  3. `params` + `File.args` (explicit Knuth top-down passing);
  4. `pk.scope` + `fk.scope` + `fk.path` (qualified keys and instance selection);
  5. `block.column(fk_field)` inside `shape` strings (row-level FK dereference);
  6. `[keys]` + `fk.key` + `KeySet.when` (polymorphic roles, also overloaded for intra-component
     cross-list uniqueness in SSM's `source = ["sources.pname", "fileinput.pname"]`);
  7. `[observations]` and prose `RULES`.

Meanwhile, [constraint-audit.md](constraint-audit.md) showed that DFNs still fully express only
20 of 166 sampled MF6 input constraints (~12%).

### 2. Conflating file layout with logical semantics

Why do `params` and `args` exist in PR #417 at all? Not because an exchange is conceptually a
function called by `mfsim.nam`, but because MODFLOW 6 **splits one entity's fields across two
files**:

- `sim-nam` `EXCHANGES` writes `Exchange.(model1, model2)` outside the exchange file;
- `sim-nam` `SOLUTIONGROUP` writes `Solution.models` outside the solution file;
- `model-nam` `PACKAGES` writes `Package.name` outside the package file;
- `ssm` `FILEINPUT` writes `Spc.flow_package` outside the SPC/SPCA file;
- `lak` `TABLES` writes `Laktab.lakeno` outside the table file.

That file splitting is a **layout** fact, not a semantic parameter-passing mechanism. Putting
simulation-wide graph semantics onto per-file DFN fields forces every file consumer (`mf6ivar`,
IDM, parsers) to carry relational validation machinery, while giving relational validators a
tree-constrained syntax that cannot cleanly express graph queries.

---

## The three-part specification framework

The solution is **one framework with three orthogonal subcomponents** (not competing alternatives).
Each layer answers one question and serves a distinct set of consumers:

```
                   ┌──────────────────────────────────────────────┐
                   │  1. Logical Schema (Relational / ACSet Graph)│
                   │  Entities, domains, fields, graph arrows,    │
                   │  roles/traits, option labels, period regimes │
                   └──────────────────────┬───────────────────────┘
                                          │
              ┌───────────────────────────┼───────────────────────────┐
              ▼                           ▼                           ▼
┌───────────────────────────┐ ┌───────────────────────┐ ┌───────────────────────────┐
│ 2. Constraints / Rules    │ │ 3a. File Layout IDL   │ │ 3b. Runtime Memory IDL    │
│ (Relational / Datalog)    │ │ (Lenses to MF6 ASCII  │ │ (Lenses to MF6 Memory     │
│ Derived relations and     │ │ and binary files)     │ │ Manager / BMI / API)      │
│ cross-component checks    │ │                       │ │                           │
└───────────────────────────┘ └───────────────────────┘ └───────────────────────────┘
                                          │
                                          ▼
                              ┌───────────────────────┐
                              │ 3c. NetCDF Profile    │
                              │ (CF / UGRID / MF6     │
                              │ grouped & ungrouped)  │
                              └───────────────────────┘
```

| Layer | Question it answers | Format | Primary consumers |
|---|---|---|---|
| **1. Logical schema** | *What is a simulation?* Entities, grids, tables, typed fields, graph arrows, roles, logical vs. directive options, period semantics. | Declarative TOML/JSON | `flopy4` object model & xarray `DataTree`, layout converters (`RCH ↔ RCHA`), SQL/NetCDF schemas, external tools |
| **2. Constraints / rules** | *When is a simulation valid?* Cross-component derived relations and invariants (`flow_model`, `no_advanced_transport`, `OBS`, `MVR ⇒ MVT`, `TOP > BOT`, SFR acyclicity). | Small relational rule language (Datalog subset) | `flopy4` validators, SQLite/DuckDB test harness, standalone MF6 linters |
| **3a. File layout IDL** | *How does MF6 serialize (1) to input files?* Blocks, headers, keywords, `tagged`, 1-based `index`, `allow_zero`, `READASARRAYS`, parent-hosted fields (`hosts`), parse-time inputs. | Lean per-file DFN TOML | MF6 `mf6ivar` & IDM, `flopy4` parser/writer/codegen |
| **3b. Runtime memory IDL** | *How does MF6 expose (1) in memory?* Memory addresses, `runtime_dims`, `set_in`, `readonly`, `output`/`budget`/`obs_type`, encoding flags. | Memory catalog TOML | `modflowapi`, BMI/XMI clients, MF6 memory manager docs |
| **3c. NetCDF profile** | *How does MF6 / FloPy serialize (1) to NetCDF?* Grouped archive vs. ungrouped MF6 NetCDF flattening, CF/UGRID attributes. | Convention spec ([representation.md](../xarray/representation.md)) | `flopy4` xarray/NetCDF writers, MF6 NetCDF reader, GIS tools |

### IDL vs. ACSet: why the framework needs both

Two established formalisms sit at opposite ends of this stack:

- **IDL (Interface Definition Language)**—prior art: Protocol Buffers, FlatBuffers, OpenAPI,
  Kaitai Struct. An IDL specifies the exact **shape and wire encoding of messages or files at an
  interface boundary**: field names, wire types, keywords, nesting, byte/token framing, and
  versioning. It is **local and tree-shaped** (one file or API payload at a time). MF6's v1 and v2
  DFNs are an IDL for MF6 input files and runtime memory.
- **ACSet (Attributed C-Set)**—prior art: Codd's relational model, and specifically categorical
  data structures for technical computing (Patterson, Lynch & Fairbanks, 2022, AlgebraicJulia).
  Strip away the category-theory name: an ACSet schema is a **small, finite, directed multigraph**
  whose nodes are **entity sets** (tables such as `Model`, `Exchange`, `Package`, `Cell`,
  `Period`, `Reach`, `BoundaryEntry`) and **scalar attribute types** (`Float64`, `Int64`, `String`,
  `Bool`, enums), and whose arrows are **typed foreign keys** (`model1: Exchange → Model`,
  `cell: WelEntry → Cell`) and **data attributes** (`q: WelEntry → Float64`,
  `k11: Cell → Float64`).

You do not need Julia or category-theory libraries to adopt the ACSet model—an ACSet schema is
plain TOML/JSON representing a strictly normalized relational graph. What the perspective provides
is architectural discipline:

| Aspect | File Layout IDL (Layer 3a) | Logical Schema / ACSet (Layer 1) |
|---|---|---|
| Primary unit | One input file (`sim-nam`, `exg-gwfgwf`, `gwf-rcha`) | The connected simulation graph |
| Topology | Spanning tree of `file` bindings | Directed graph (edges navigable in any direction) |
| `Exchange` models | `exgmnamea`/`exgmnameb` in `sim-nam`, mapped via `hosts` | Ordinary arrows `model1`, `model2: Exchange → Model` |
| `RCH` vs. `RCHA` | Two separate file definitions (`gwf-rch`, `gwf-rcha`) | One logical `Recharge` concept; two partial lenses onto it |
| Roles / interfaces | Not needed by the file parser | Explicit traits (`MoverProvider`, `MoverReceiver`, `Bound`, `Observable`) with key domains |
| File quirks (`MODELNAMES`, `READASARRAYS`, `CONSTANT`, 1-based `index`, `FILEIN`, UZF fillers) | Core content of the IDL | Absent—handled by the layout lens |

### Why Datalog for Layer 2 (and not for Layer 1)

Layer 1 (entities, columns, foreign-key arrows, roles) is static structure and belongs in plain
TOML/JSON, **not** Datalog.

Layer 2 (derived relations and cross-component constraints) is where a **Datalog subset** fits
naturally:

- [ddl-next-steps.md](ddl-next-steps.md) showed that the relational model matches MF6's input
  contract (128/131 agreement with MF6, zero false alarms on 309 models once corrected), but raw
  SQL was too verbose to author (~1,900 lines for 30 components because SQL repeats table
  definitions, composite keys, and join plumbing).
- Datalog is declarative relational logic without SQL's boilerplate—plus native recursion. It is
  **not** Turing-complete (guaranteed termination, no side effects), so it respects
  [factoring.md](factoring.md)'s design rule against embedding a general programming language in
  the specification.
- Every cross-component constraint that caused friction in PR #417 and
  [constraint-audit.md](constraint-audit.md) becomes 1–3 uniform lines:

```prolog
% Derived graph relations (replaces RULES["flow_model"] and flow-model-param.md)
flow_model(tm, fm) :-
    exchange(_, typ, fm, tm),
    typ in {"exg-gwfgwt", "exg-gwfgwe"}.

% Models visible to a mover (replaces params, copy rules, and RULES["exchange_models"])
mvr_model(mvr, m) :- owner(mvr, m), model(m).
mvr_model(mvr, m) :- owner(mvr, exg), exchange_model(exg, m).

% Advanced transport pairing (replaces RULES["no_advanced_transport"])
apt_paired(tm, fp) :-
    package(tm, p, typ), apt_type(typ), flow_pkg_name(p, fp).

% Violations are derived predicates
err_mvr_not_mover(mvr, p) :-
    mvr_pkg(mvr, m, p), !mover_enabled(p).

err_spc_bad_bound(spc, n) :-
    spc_target(spc, fp),
    !apt_paired(pkg_model(owner(spc)), fp),
    spc_entry(spc, _, n),
    !role_key(fp, "bound", n).

% Graph acyclicity (one of the 5 SQL misfits in constraint-audit.md)
sfr_reaches(a, b) :- sfr_edge(a, b).
sfr_reaches(a, c) :- sfr_edge(a, b), sfr_reaches(b, c).
err_sfr_cycle(r)  :- sfr_reaches(r, r).
```

Pragmatically, non-recursive rules compile mechanically to **SQLite/DuckDB views** (reusing the
`ddl-slice` harness) or direct Python checks over `flopy4` objects; recursive rules compile to
`WITH RECURSIVE` CTEs or small graph checks. No external Datalog runtime dependency is required.

---

## How the hard cases simplify

### 1. Parent-hosted fields (`hosts`) replace `params` and `File.args`

In Layer 3a (`formats/mf6_files/`), a binding `file` field declares which **logical attributes of
the child** are serialized on the parent's binding row:

```toml
# formats/mf6_files/sim-nam.toml
[blocks.exchanges.fields.exchanges.item.fields.exgfile]
type = "file"
direction = "in"
component = "exchange"
component_ftype = "exgtype"
hosts = { model1 = "exgmnamea", model2 = "exgmnameb" }

# formats/mf6_files/gwf-nam.toml
[blocks.packages.fields.packages.item.fields.fname]
type = "file"
direction = "in"
component = "package"
component_ftype = "ftype"
hosts = { name = "pname" }

# formats/mf6_files/gwt-ssm.toml
[blocks.fileinput.fields.fileinput.item.fields.spc6_filename]
type = "file"
direction = "in"
component = ["utl-spc", "utl-spca"]
hosts = { flow_package = "pname" }
```

This single mechanism unifies `sim-nam` (`models`, `exchanges`, `solutiongroup`), `model-nam`
(`packages`), `ssm` (`fileinput`), and `lak` (`tables`):

- **Exchanges, GNC, and MVR:** `Exchange` owns `model1` and `model2` directly in Layer 1.
  `gwf-gnc` and `gwf-mvr` declare **no `params`**, and `exg-gwfgwf` needs **no copy rules**.
  `MODELNAMES` in `gwf-mvr.toml` is a **layout** option present iff `owner` is an `Exchange` (so
  the writer emits it automatically and the logical model does not store it).
- **Parse-time inputs:** Across all 146 MF6 components, the *only* cross-file facts needed to
  **parse** bytes/tokens into structured data are:
  1. grid/time array dimensions (`nlay`, `nrow`, `ncol`, `ncpl`, `nodes`, `nper`);
  2. `ncelldim` for `cellid`s (default: owning model's grid; for the 5 spatial exchanges and
     `gwf-gnc`, `cellid.model = "model1" | "model2"`, resolved against the exchange's hosted
     `model1`/`model2` or the owning model when `gwf-gnc` sits under a `Model`);
  3. the owning component's `[observations]` wire forms when parsing `utl-obs`.
  Neither `utl-spc`/`utl-spca`, `gwf-mvr`, nor `gwt-ssm` needs cross-file parameters to parse.
- **SSM, SPC, SPCA, and `flow_model`:** `Spc` and `Spca` have `flow_package` populated via
  `hosts` from `Ssm.fileinput`—resolving the "SSM row" question in
  [binding-navigation.md](binding-navigation.md#the-ssm-row) uniformly with name-file rows.
  `flow_model`, `no_advanced_transport`, mutual exclusion of `sources` and `fileinput`, and SPC-vs.-SPCA
  address matching (`bound` key vs. `ncpl` alignment) all live in Layer 2.
- **RCH / RCHA, WEL / WELG, and STO `STORAGECOEFFICIENT`:** Layer 1 defines one logical concept
  and marks option labels (`logical`, `layout`, `directive`) plus derivation stage (`constant`,
  `edit`, `run`). Layer 3a maps each file layout (`gwf-rch`, `gwf-rcha`, `gwf-wel`, `gwf-welg`)
  onto the logical concept with its partial-lens conditions (constraint kind `L` from
  [constraint-audit.md](constraint-audit.md)).
- **`modflowapi` runtime memory (Layer 3b):** Runtime memory variables map to Layer 1 logical
  quantities and explicitly record layout encoding flags (`K22OVERK`, `STORAGECOEFFICIENT`) so API
  callers know what values an array holds in memory ([dfn-gaps.md](dfn-gaps.md#memory-catalog)).

---

## Proposed layout in `modflow-devtools`

A key simplification: **you do not hand-write 146 logical files.** Roughly 90% of components have
a 1:1 correspondence between their logical fields and their file fields. Layer 1 defines the
top-level simulation graph, the roles, and **only the ~15–20 logical concepts where logical ≠
file layout** (variants like `rch`/`rcha`, `evt`/`evta`, `wel`/`welg`, `spc`/`spca`; split-file
entities like `exchange`, `solution`; EAV/placeholder packages like `sfr`, `lak`, `maw`, `uzf`;
static derivations like `sto`, `npf`). Every other component inherits its logical structure
directly from its file IDL, filtered by option labels.

```
modflow_devtools/spec/             # (or dfns/ v2)
├── logical/                       # Layer 1: Encoding-free domain model
│   ├── simulation.toml            # Entity graph: Simulation, Tdis, Model, Exchange, Solution, Package, Utility
│   ├── roles.toml                 # Traits & key domains: mover_provider, mover_receiver, bound, observable
│   └── concepts/                  # Overrides only where logical != file layout (~15–20 files)
│       ├── recharge.toml          # Logical Recharge (RCH / RCHA lenses + partiality conditions)
│       ├── evap.toml              # Logical Evapotranspiration (EVT / EVTA)
│       ├── stress_grid.toml       # List <-> grid-array lens rules (CHD/CHDG, WEL/WELG, ...)
│       ├── spc.toml               # Logical boundary concentration (SPC / SPCA)
│       └── ...
├── rules/                         # Layer 2: Cross-component derived relations & constraints
│   └── constraints.dl             # Declarative Datalog rules (compilable to SQLite views / Python checks)
└── formats/                       # Layer 3: External IDLs & lenses
    ├── mf6_files/                 # Lean per-file DFN IDL (MF6 mf6ivar / IDM / flopy4 codec)
    │   ├── sim-nam.toml
    │   ├── exg-gwfgwf.toml
    │   └── ... (146 files)
    ├── mf6_memory/                # Runtime Memory Manager / modflowapi / BMI catalog
    │   └── ...
    └── mf6_netcdf/                # NetCDF / CF / UGRID profile specification (grouped & ungrouped)
```

### Sketch of `logical/simulation.toml` and `logical/roles.toml`

```toml
# logical/simulation.toml
[entities.simulation]
singleton = true

[entities.tdis]
owner = "simulation"
singleton = true

[entities.model]
owner = "simulation"
key = "name"
attrs = { model_type = "string", grid = "discretization" }

[entities.exchange]
owner = "simulation"
arrows = { model1 = "model", model2 = "model" }
attrs = { exchange_type = "string" }

[entities.solution]
owner = "simulation"
arrows = { models = "set<model>" }

[entities.package]
owner = ["model", "exchange"]
key = { column = "name", scope = "owner" }

[entities.spc]
owner = "package"          # gwt-ssm or gwe-ssm
arrows = { flow_package = "package" }
```

```toml
# logical/roles.toml
[roles.mover_provider]
key_kind = "index"         # feature id or 1..maxbound
gate_option = "mover"

[roles.mover_receiver]
key_kind = "index"
gate_option = "mover"

[roles.bound]
key_kind = "index"         # excludes ncpl-aligned layer-array packages (RCHA, EVTA)

[roles.layer_array_bound]
key_kind = "ncpl_align"    # pairs with utl-spca

[roles.observable]
key_kind = "obs_dispatch"  # target declares [observations]
```

---

## Step-by-step plan

Each phase has concrete deliverables and an explicit check before moving on. Phases 0–4 happen in
`modflow-devtools` (and the `ddl-slice` test harness); Phase 5 updates `flopy4`; Phase 6
publishes v2.0.

### Phase 0: Freeze accretion and settle the boundary

- [x] Mark [flow-model-param.md](flow-model-param.md) superseded and park
      `modflow-devtools#417` (`binding-params`).
- [x] Settle Phase 0 packaging decisions: new `modflow_devtools/spec/` package (clean break from
      `modflow_devtools/dfns/`), separate `formats/mf6_memory/<component>.toml` files, and a single
      `logical/options.toml` catalog for all 224 distinct option names.
- [x] Draft the boundary contract in [boundary-contract.md](boundary-contract.md) listing every
      attribute allowed in `formats/mf6_files/`, `formats/mf6_memory/`, `logical/`, and `rules/`,
      plus cross-layer static validation invariants.
- [ ] Confirm with MF6 / `modflowapi` stakeholders that each consumer's artifact contract in
      [boundary-contract.md](boundary-contract.md#package-layout-and-consumer-matrix) matches
      upstream expectations (`mf6ivar`/IDM → `formats/mf6_files/`; `modflowapi` →
      `formats/mf6_memory/` + `logical/`; `flopy4` → all three layers).

**Exit check:** [boundary-contract.md](boundary-contract.md) reviewed and agreed; ready to begin
Phase 1 in `modflow-devtools`.

### Phase 1: Build the minimal logical core (`logical/`)

- [ ] Define Pydantic models in `modflow-devtools` for `simulation.toml`, `roles.toml`, and
      `concepts/*.toml` (entity sets, arrows, role implementations with key domains, layout-lens
      bindings and partiality conditions).
- [ ] Port the hand-labelled option classifications from
      [option-classification.md](option-classification.md) (`logical`, `layout`, `directive`,
      `mixed` + `schema`/`binding` option attributes + derivation stage `constant`/`edit`/`run`)
      into DFN schema metadata.
- [ ] Author the initial `concepts/` overrides for the core variant and split-file families:
      `recharge` (`gwf-rch`/`gwf-rcha`), `evap` (`gwf-evt`/`gwf-evta`), grid-array stresses
      (`*g` vs. list), `spc` (`utl-spc`/`utl-spca`), `sto` (`STORAGECOEFFICIENT`), and `npf`
      (`K22OVERK`).
- [ ] Write a static cross-layer validator checking that every `hosts` target in `formats/mf6_files/`
      names an entity attribute/arrow in `logical/simulation.toml`, every role impl names a valid
      column or dimension, and every variant lens names valid file layouts.

**Exit check:** All 146 components resolve cleanly to a logical description (either via an explicit
`concepts/` file or 1:1 projection from `formats/mf6_files/`), with zero unmapped options.

### Phase 2: Slim down the file-format IDL (`formats/mf6_files/`)

- [ ] Replace `params`, `File.args`, `ForeignKey.param`, `RULES`, and cross-component `KeySet`s
      with `hosts` on binding `file` fields (`sim-nam`, `model-nam`, `gwt-ssm`, `gwe-ssm`,
      `gwf-lak`, `gwf-sfr`).
- [ ] Simplify `ForeignKey` to local references only (`path` + optional local `scope`), eliminating
      the 5-field union and cross-DFN FK validator gymnastics.
- [ ] Keep `cellid.model = "model1" | "model2"` on the 6 two-model components (`exg-*`, `gwf-gnc`),
      validated directly against `Exchange`'s `model1`/`model2` arrows in `logical/simulation.toml`.
- [ ] Replace boolean `fill_forward` + ad hoc grid-array caveats with explicit period persistence
      metadata aligned with [representation.md](../xarray/representation.md#how-periods-persist)
      and [dfn-gaps.md](dfn-gaps.md).
- [ ] Regenerate DFN snapshots and `schema.json`; verify `mf6ivar` template rendering is unchanged.

**Exit check:** Measurable simplification of `schema.py` (target: cut cross-component relation
machinery by ≥50%), clean snapshot diffs, and unchanged `mf6ivar` output.

### Phase 3: Separate and align the runtime memory IDL (`formats/mf6_memory/`)

- [ ] Decouple `[memory]` and `runtime_dims` into a clean companion schema/module (either separate
      files under `formats/mf6_memory/` or an isolated top-level section with its own validator),
      so input-file parsing and runtime API metadata evolve independently.
- [ ] Link memory variables to **logical** quantities (fixing the missing `source` mappings on
      `bound`, `nodelist`, and `RCHA` noted in [dfn-gaps.md](dfn-gaps.md#memory-catalog)).
- [ ] Add explicit encoding-flag annotations (e.g., `K22OVERK` on `k22`, `STORAGECOEFFICIENT` on
      `ss`) and a `settable` distinction where `readonly = false` is ambiguous for `modflowapi`.

**Exit check:** `modflowapi` can determine for every writable memory array both its logical
meaning and whether an active layout option changes its units/interpretation.

### Phase 4: Formalize the relational constraint layer (`rules/`)

- [ ] Specify a tiny, well-defined Datalog subset (conjunctive rules, stratified negation,
      comparisons, equality, and linear recursion) and a small parser/validator in
      `modflow-devtools` that type-checks predicates against `logical/` tables and columns—eliminating
      the silent join-typo failure mode observed in [ddl-next-steps.md](ddl-next-steps.md#6-stop-views-failing-silently).
- [ ] Author `rules/constraints.dl` covering:
  - all cross-component FKs and roles previously in PR #405–#417 (`exchange_models`, `flow_model`,
    `no_advanced_transport`, `mover_enabled`, `mover_provider`/`mover_receiver`/`bound`,
    `SPCA` ↔ `RCHA`/`EVTA`, mutual exclusion of SSM `sources` and `fileinput`);
  - `OBS` (`obstype`, `id`, `id2`, and target `BOUNDNAMES` check);
  - core K5 option coherence, K8 co-occurrence/consistency (`MVR ⇒ MVT`, `LKT ⇒ LAK`, exchange
    grid equality), and K10 checks (`TOP > BOT`, SFR reciprocity and acyclicity).
- [ ] Build a generator compiling `logical/` + `rules/constraints.dl` into SQLite DDL + views
      (replacing the hand-written 1,900-line `ddl-slice` SQL—this is also
      [ddl-next-steps.md](ddl-next-steps.md#7-try-generating-one-packages-ddl-from-its-dfn) Step 7).
- [ ] Run the generated checker against the 260 registry corpus models, the 49 autotest models,
      and a frozen set of unseen models (`modflow6-examples` + held-out MF6 autotests,
      [ddl-next-steps.md](ddl-next-steps.md#5-run-the-rules-on-models-they-havent-seen) Step 5).

**Exit check:** Generated SQLite views match or exceed the hand-written `ddl-slice` (≥128/131
agreement with MF6, <2% false alarms on unseen valid models, zero silent join failures), while
remaining concise enough for humans to read and maintain as the constraint specification.

### Phase 5: Connect `flopy4` to the layered specification

- [ ] Update `flopy4 mf6 sync` to read `formats/mf6_files/` + `logical/`:
  - generate `hosts`-backed attributes uniformly on `Exchange`, `Solution`, `Package`, and
    `Spc`/`Spca` (resolving [binding-navigation.md](binding-navigation.md) and #226/#259 with one
    attach operation);
  - emit variant flags (`readasarrays`, `readarraygrid`) as class constants and derive
    `MODELNAMES` from `owner is Exchange` ([factoring.md](factoring.md#three-structural-changes));
  - preserve option labels and period persistence on generated field metadata.
- [ ] Simplify [LoadContext](../../../../flopy4/mf6/load_context.py) to read `cellid.model` directly
      from `Exchange.(model1, model2)` via `hosts`.
- [ ] Replace ad hoc searches in [keys.py](../../../../flopy4/mf6/keys.py) (`_unbound`,
      `_binding_package`, `_ssm_package`, `_flow_model`) with evaluation of Layer 2 rules (in-memory
      Python evaluator or SQLite export), adding the 22 previously missed `OBS` checks.
- [ ] Wire option labels and `concepts/` lenses into:
  - `to_xarray()` / `from_xarray()` (separating logical data from layout `encoding` per
    [layout-logical-decisions.md](layout-logical-decisions.md#track-c-the-representation));
  - end-to-end `RCH ↔ RCHA` and `WEL ↔ WELG` conversions reporting partiality conditions from the
    lens specification;
  - Tier E cross-engine equivalence normalization.

**Exit check:** Fewer lines of navigation and validation code in `flopy4` than before, all existing
tests and corpus round trips pass, `RCH ↔ RCHA` converts corpus models with result-equal MF6 runs,
and `OBS` checks catch all 22 broken copies.

### Phase 6: Document, version, and publish DFN v2.0

- [ ] Rewrite `modflow-devtools/docs/md/dfnspec.md` around the three-layer architecture (plain
      language up front, theory notes in an appendix).
- [ ] Verify multi-consumer readiness:
  - MF6 `mf6ivar` / IDM builds cleanly from `formats/mf6_files/`;
  - `modflowapi` consumes `formats/mf6_memory/` + `logical/`;
  - `flopy4` consumes all three layers.
- [ ] Publish `modflow-devtools` 2.0 and post a summary of the layered design and empirical
      results to [discussion #287](https://github.com/modflowpy/pyphoenix-project/discussions/287).

---

## Open questions and failure criteria

### Open questions to settle in Phase 0–1

1. **Physical packaging of `formats/mf6_memory/` (settled in Phase 0):** Separate per-component
   files (`formats/mf6_memory/<component>.toml`) inside a new `modflow_devtools/spec/` package.
   See [boundary-contract.md](boundary-contract.md#settled-phase-0-decisions).
2. **In-memory vs. SQLite execution of Layer 2 in `flopy4`:** For fast interactive `pkg.validate()`
   calls, should `flopy4` compile `rules/constraints.dl` to lightweight Python functions over the
   object graph (using SQLite only for full-simulation checks / CI), or export metadata tables to
   in-memory SQLite? (Note: only metadata and list keys are needed for K5–K8; gridded arrays stay
   untouched unless K10 checks are requested.)
3. **Coexistence with MMP schedule:** Phases 0–2 are low-risk and clarify `modflow-devtools` 2.0
   before any public freeze; Phases 3–5 can land incrementally without blocking `flopy4` MMP
   tracks ([layout-logical-decisions.md](layout-logical-decisions.md#not-before-mmp)).

### What would invalidate this plan

- **Phase 1–2 fails** if splitting `logical/` from `formats/mf6_files/` produces *more* total
  schema code and specification prose than PR #417, or requires >40 hand-written `concepts/` files
  instead of ~15–20 overrides.
- **Phase 4 fails** if compiling `rules/constraints.dl` to SQLite/Python requires inventing a
  general-purpose expression language (violating [factoring.md](factoring.md)), or fails the
  unseen-model test (>2% false alarms on valid MF6 models).
- **Phase 5 fails** if `flopy4` still needs package-specific navigation workarounds outside `hosts`
  and Layer 2 graph queries.
