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

- [x] Define Pydantic models in `modflow-devtools` for `simulation.toml`, `roles.toml`, and
      `concepts/*.toml` (entity sets, arrows, role implementations with key domains, layout-lens
      bindings and partiality conditions).
- [x] Port the hand-labelled option classifications from
      [option-classification.md](option-classification.md) (`logical`, `layout`, `directive`,
      `mixed` + `schema`/`binding` option attributes + derivation stage `constant`/`edit`/`run`)
      into `logical/options.toml`.
- [x] Author the `concepts/` overrides (20 files) for variant, split-file, advanced, and
      layout-encoded families (`recharge`, `evap`, `chd`/`drn`/`ghb`/`riv`/`wel`, `spc`, `sto`,
      `npf`, `mvr`, `csub`, `dfw`, `lak`, `maw`, `sfr`, `uzf`, `prt_prp`, `prt_oc`, `solver`).
- [x] Write a static cross-layer validator checking that every `hosts` target in `formats/mf6_files/`
      names an entity attribute/arrow in `logical/simulation.toml`, every role impl names a valid
      column or dimension, and every variant lens names valid file layouts.

**Exit check:** All 129 components resolve cleanly to a logical description (either via an explicit
`concepts/` file or 1:1 projection from `formats/mf6_files/`), with zero unmapped options across
both the `v2.0.0.dev3` snapshots and MF6 6.9 DFNs.

### Phase 2: Slim down the file-format IDL (`formats/mf6_files/`)

- [x] Replace `params`, `File.args`, `ForeignKey.param`, `RULES`, and cross-component `KeySet`s
      with `hosts` on binding `file` fields (`sim-nam`, `model-nam`, `gwt-ssm`, `gwe-ssm`,
      `gwf-lak`, `gwf-sfr`).
- [x] Simplify `ForeignKey` to local references only (`path` or `<=dim`, plus optional local
      `scope`), eliminating the 5-field union and cross-DFN FK validator gymnastics.
- [x] Keep `cellid.model = "model1" | "model2"` on the 6 two-model components (`exg-*`, `gwf-gnc`),
      validated directly against `Exchange`'s `model1`/`model2` arrows in `logical/simulation.toml`.
- [x] Replace boolean `fill_forward` + ad hoc grid-array caveats with explicit `persistence`
      (`none`, `replace`, `per_array`, `per_setting`) and `empty_clears` metadata aligned with
      [representation.md](../xarray/representation.md#how-periods-persist) and
      [dfn-gaps.md](dfn-gaps.md).
- [x] Generate `formats/mf6_files/schema.json` and verify `Block.render()` / `Component.render()`
      parity (0/129 diffs against legacy `Dfns`).

**Exit check:** Combined Layer 1 + 3a + 3b Pydantic schemas are smaller than PR #417's single
`schema.py` (2,716 vs. 2,906 lines), with 0/129 render diffs.

### Phase 3: Separate and align the runtime memory IDL (`formats/mf6_memory/`)

- [x] Decouple `[memory]` and `runtime_dims` into standalone per-component files under
      `formats/mf6_memory/` with their own schema, JSON Schema, and validator.
- [x] Link memory variables to **logical** quantities (`logical_source` alongside `file_source`),
      fixing the missing mappings on `bound`, `nodelist`, `RCHA`, APT period arrays, and model `x`.
- [x] Add explicit `encoding_flags` annotations (`k22overk`, `k33overk`, `storagecoefficient`,
      unit/length/time conversion, `compression_indices`, `flow_reduction_length`) and explicit
      `settable` flags distinguishing writable parameters (374 variables) from directives and
      staging arrays (885 variables).

**Exit check:** `modflowapi` can determine for every writable memory array both its logical
meaning and whether an active layout option changes its units/interpretation (115 components,
1,259 variables, 0 validation issues).

### Phase 4: Formalize the relational constraint layer (`rules/`)

- [x] Specify a non-Turing-complete Datalog subset (conjunctive rules, stratified negation,
      comparisons, `in {...}`, linear recursion) with a parser and static type/safety/stratification
      checker validated against Layer 1 and Layer 3a.
- [x] Author `rules/constraints.dl` (77 rules, 47 error views, plain `@kind` categories) covering:
  - simulation graph checks and all cross-component FKs and roles (`exchange_model`, `flow_model`,
    `apt_paired`, `mover_enabled`, `mover_provider`/`mover_receiver`/`bound`, `SPCA` ↔ `RCHA`/`EVTA`,
    mutual exclusion of SSM `sources` and `fileinput`);
  - `OBS` (`obstype`, `id`, `id2`, and target `BOUNDNAMES` check);
  - option coherence, package co-occurrence and cross-component consistency (`MVR` with `MVT`/`MVE`,
    `LKT`/`SFT`/`MWT`/`UZT` with their flow packages, exchange grid equality), and structural checks
    (`TOP > BOT`, SFR reciprocity and acyclicity).
- [x] Build a generator compiling `logical/` + `rules/constraints.dl` into SQLite `STRICT` /
      `COLLATE NOCASE` DDL + views (including `WITH RECURSIVE` CTEs and per-component
      `component_ddl`).
- [ ] Run the generated checker against the full held-out unseen model corpus
      (`modflow6-examples` + held-out MF6 autotests) beyond the 241 roundtrip corpus models already
      checked via `flopy4`.

### Phase 5: Connect `flopy4` to the layered specification

- [x] Update `flopy4 mf6 sync` to read `formats/mf6_files/` + `logical/`:
  - generate `hosts`-backed attributes uniformly on `Exchange`, `Solution`, `Package`, `Spc`/`Spca`,
    and `Laktab`/`Sfrtab`;
  - emit variant flags (`readasarrays`, `readarraygrid`) as class constants and derive `MODELNAMES`
    from `owner is Exchange`;
  - preserve option labels and period persistence on generated field metadata.
- [x] Simplify [LoadContext](../../../../flopy4/mf6/load_context.py) to read `cellid.model`
      (`"model1"`/`"model2"`) from `Exchange.(model1, model2)`.
- [x] Replace ad hoc searches in [keys.py](../../../../flopy4/mf6/keys.py) (cut from 546 to 179
      lines, strictly local keys) with cached in-memory SQLite evaluation of Layer 2 rules in
      `flopy4/mf6/rules.py` using `SAVEPOINT`/`ROLLBACK TO`, adding all `OBS` checks.
- [x] Wire option labels and `concepts/` lenses into:
  - `to_xarray()` / `from_xarray()` (`logical`/`mixed` options in `Dataset.attrs`,
    `layout`/`directive` options in `Dataset.encoding`);
  - `RCH <-> RCHA` and `WEL <-> WELG` conversions in `flopy4/mf6/convert.py` with lens partiality
    reports and verified byte-identical MF6 heads;
  - logical equivalence diffs in `flopy4/mf6/equivalence.py`.

**Exit check:** All 241 valid corpus roundtrip models pass Layer 2 validation with zero false
positives; `test106_tsnodata/alt_model` is caught for its real MF6 6.9 invalid OBS type
(`CHD-FLOW`).

### Phase 6: Document, version, and release `modflow_devtools.spec` 0.1.0

- [x] Rewrite `modflow-devtools/docs/md/dfnspec.md` around the three-layer architecture (plain
      language up front, design rationale and formal foundations in an appendix).
- [x] Decouple `modflow_devtools.spec` imports from `modflow_devtools.dfns` and verify wheel
      packaging and multi-consumer readiness (`mf6ivar`/IDM render parity, `modflowapi` memory
      catalog, `flopy4` end-to-end integration).
- [ ] Switch `modflow_devtools.spec` layer schema versions from `"2.0.0.dev0"` to `"0.1.0"` (see
      settled decisions below), dropping both the `2.0` prefix and `.devN` suffixes.
- [ ] Open PRs for `modflow-devtools` and `pyphoenix-project`, share the summary on
      [discussion #287](https://github.com/modflowpy/pyphoenix-project/discussions/287), and confirm
      layer contracts with MF6 and `modflowapi` maintainers.

---

## Settled decisions and path forward

### Settled decisions (Phases 0–6)

1. **Package and import boundary:** `modflow_devtools/spec/` is a clean break from
   `modflow_devtools/dfns/` with no runtime import dependency on `dfns` (warning-free import).
   Runtime memory metadata lives in separate per-component files under `formats/mf6_memory/`.
2. **Versioning (`0.1.0` -> `1.0.0` per layer):** Each versioned layer (`logical/`,
   `formats/mf6_files/`, `formats/mf6_memory/`) uses standard SemVer starting at `0.1.0` and
   promoting to `1.0.0` when stable, rather than continuing `2.0.0.devN`. Only `formats/mf6_files/`
   has a legacy `.dfn` predecessor (which is unversioned); `logical/`, `rules/`, and
   `formats/mf6_memory/` have no v1. Starting at `0.1.0` avoids colliding with
   `modflow_devtools.dfns` (`v2.0.0.dev0`..`v2.0.0.dev3`) and decouples spec revisions from the
   `modflow-devtools` package version.
3. **Layer 2 execution in `flopy4`:** Cached in-memory SQLite connection with `SAVEPOINT` /
   `ROLLBACK TO` (`flopy4/mf6/rules.py`), chosen over maintaining a second Python Datalog evaluator.
   One-time compile is ~10.7 ms and per-evaluation time is ~0.3 ms; spec metadata (`obs_form`,
   roles, model/exchange specs) is seeded from compiled `flopy4` classes with zero runtime DFN reads.
4. **Plain constraint kind names:** `rules/constraints.dl` and `dfnspec.md` use self-explanatory
   `@kind` names (`reference`, `option_coherence`, `co_occurrence`, `consistency`, `structural`,
   `uniqueness`, `shape`, `domain`, `conditional`, `layout`) instead of the internal `K2`..`K10`/`L`
   handles from [constraint-audit.md](constraint-audit.md).

### Path forward

Active local worktrees and commits:

- `/home/wes/dev/modflow-devtools-spec` on branch `layered-spec` (`d4d0adf1`, off `upstream/develop` `88240b45`): Layers 1, 2, 3a, 3b, rewritten `dfnspec.md`, 42 passing spec tests.
- `/home/wes/dev/pyphoenix-layered-spec` on branch `layered-spec` (`c04c6018e`, off `upstream/develop` `9fc11be7a`): Phase 5 `flopy4` integration, 360+ targeted tests and 241 roundtrip corpus models passing.
- `/home/wes/dev/pyphoenix-project` on branch `dev-plans-polish`: planning docs (`layered-spec-plan.md`, `boundary-contract.md`).

Next concrete steps:

1. **Bump spec schema versions to `"0.1.0"`** in `/home/wes/dev/modflow-devtools-spec` (`CURRENT_LOGICAL_VERSION`, `CURRENT_FILE_SPEC_VERSION`, `CURRENT_MEMORY_SPEC_VERSION`, all TOML files under `modflow_devtools/spec/logical/`, `dfnspec.md`, and `autotest/spec/` tests). Re-run `pytest autotest/spec/`, `ruff`, `mypy`, `codespell`, and targeted `flopy4` tests.
2. **Push and open the `modflow-devtools` PR** (`wpbonelli/modflow-devtools:layered-spec` -> `MODFLOW-ORG/modflow-devtools:develop`, superseding #417). Review Layer 3a with MF6 maintainers (`mf6ivar`/IDM) and Layer 3b + Layer 1 with `modflowapi` maintainers.
3. **Post the design and empirical summary to discussion #287** in `pyphoenix-project` (and update/push `dev-plans` PR #537 with these plan updates if desired).
4. **Land `modflow-devtools` PR first, then update `pyphoenix-layered-spec` `pyproject.toml`** to pin the merged `modflow-devtools` commit/release, rebase `layered-spec` onto `upstream/develop`, and open the `pyphoenix-project` PR.
5. **Follow-up validation and coverage (separate PRs after initial merge):**
   - Run Layer 2 rules across the full held-out `modflow6-examples` and MF6 autotest suites to verify unseen-model false-alarm rate (<2%) and view coverage via `diagnose_views`.
   - Run `rcha_to_rch` / `rch_to_rcha` across corpus models containing `RCHA` as an automated parity check.
   - Generate and check in (or sync via registry) `formats/mf6_files/*.toml` and `formats/mf6_memory/*.toml` artifacts once upstream MF6 decides how `mf6ivar` and release assets will ship them, and update `v2.0.0.dev3` snapshots to MF6 6.9 (then add `local_xy`/`local_xy_offset` layout lenses to `concepts/prt_prp.toml`).
   - Add Layer 3c (`formats/mf6_netcdf/`) when the NetCDF/CF/UGRID profile stabilizes alongside `flopy4`'s xarray/NetCDF work.
   - Migrate `mf6ivar`/IDM in `modflow6` to read `formats/mf6_files/` and replace hardcoded `pkgvars` in `modflowapi/extensions/datamodel.py` with `formats/mf6_memory/` + `logical/`.

### What would invalidate this plan

- **Phase 4 unseen-model check fails** if running `rules/constraints.dl` on held-out valid MF6 models produces >2% false alarms that cannot be fixed by correcting overly narrow rules.
- **Multi-consumer adoption stalls** if `mf6ivar` or `modflowapi` require attributes that break the Layer 3a / Layer 3b / Layer 1 boundary rather than extending their respective layer cleanly.
