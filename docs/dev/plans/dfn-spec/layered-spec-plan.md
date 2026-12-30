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
│ (Relational / SQL views)  │ │ (Lenses to MF6 ASCII  │ │ (Lenses to MF6 Memory     │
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
| **2. Constraints / rules** | *When is a simulation valid?* Cross-component derived relations and invariants (`flow_model`, `no_advanced_transport`, `OBS`, `MVR ⇒ MVT`, SFR acyclicity). | SQLite tables and views (`logical/constraints.sql`) | `flopy4` validators, SQLite/DuckDB test harness, standalone MF6 linters |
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
| Roles / interfaces | Not needed by the file parser | Explicit traits (`mover_provider`, `mover_receiver`, `bound`, `layer_array_bound`) with key domains |
| File quirks (`MODELNAMES`, `READASARRAYS`, `CONSTANT`, 1-based `index`, `FILEIN`, UZF fillers) | Core content of the IDL | Absent—handled by the layout lens |

### Why SQL for Layer 2

Layer 1 (entities, columns, foreign-key arrows, roles) is static structure and belongs in plain
TOML. Layer 2 (derived relations and cross-component constraints) is relational logic, written as
SQLite `STRICT` tables and views in `logical/constraints.sql`. Each `err_*` or `warn_*` view
returns the rows that break one rule:

```sql
CREATE VIEW flow_model AS ...          -- a transport model's flow model, via its exchange
CREATE VIEW mvr_model AS ...           -- models visible to a mover
CREATE VIEW err_npf_newton_perched AS ...
```

- [ddl-next-steps.md](ddl-next-steps.md) showed that the relational model matches MF6's input
  contract (128/131 agreement with MF6, no false alarms on 309 models once corrected).
- The earlier hand-written SQL was long (about 1,900 lines for 30 components) because it repeated
  every component's table definitions. `constraints.sql` has only the tables the rules read, and a
  consumer fills them from its own objects. It holds 46 rules in about 1,400 lines, comments
  included.
- Any language with SQLite bindings can run it, with no rule engine to maintain.

We first wrote these rules in a small Datalog subset compiled to SQLite, but that meant maintaining
our own parser, checker and compiler. Plain SQL silently accepts a misspelled component or option
name, so `validate_constraints` checks those names against the file specs.

Per-cell array checks such as `TOP > BOT` stay out of this layer, since they would need a row per
cell. They belong in array code.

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
  onto the logical concept. The conditions under which a conversion fails (constraint kind `L` from
  [constraint-audit.md](constraint-audit.md)) live in the converters.
- **`modflowapi` runtime memory (Layer 3b):** Runtime memory variables map to Layer 1 logical
  quantities and explicitly record layout encoding flags (`K22OVERK`, `STORAGECOEFFICIENT`) so API
  callers know what values an array holds in memory ([dfn-gaps.md](dfn-gaps.md#memory-catalog)).

---

## Layout in `modflow-devtools`

**Nobody hand-writes 146 logical files.** Layer 1 defines the simulation graph, the roles, the
option catalog, and the eight list/array variant pairs (such as `gwf-rch` and `gwf-rcha`). Every
other component takes its logical structure from its file spec, filtered by option labels.

```
modflow_devtools/spec/
├── registry.py                    # Load specs from a local directory or a release
├── logical/                       # Layers 1 and 2: encoding-free model and its constraints
│   ├── simulation.toml            # Entity graph, model metadata, variant pairs
│   ├── roles.toml                 # mover_provider, mover_receiver, bound, layer_array_bound
│   ├── options.toml               # Option labels, common and per component
│   ├── constraints.sql            # Tables, derived views, rules and their messages
│   └── constraints.py             # Load, seed, validate, evaluate
└── formats/                       # Layer 3: encoding IDLs
    ├── mf6_files/                 # Per-file input spec (mf6ivar / IDM / flopy4 codec)
    ├── mf6_memory/                # Memory manager / modflowapi / BMI catalog
    └── mf6_netcdf/                # Reserved for the NetCDF profile
```

There are no per-concept logical files. An earlier version had 20 (`concepts/*.toml`), which we
replaced with the variant pairs. Add logical fields for a pair when a converter needs them.

### Sketch of `logical/simulation.toml` and `logical/roles.toml`

```toml
# logical/simulation.toml
[models.gwf-nam]
dependent_variable = "head"
solution = "sln-ims"
discretizations = ["gwf-dis", "gwf-disv", "gwf-disu"]

[variants.gwf-rcha]
base = "gwf-rch"
option = "readasarrays"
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
```

Observable components aren't a role. They are the ones whose file spec has `[observations]`.

---

## Step-by-step plan

Each phase has concrete deliverables and an explicit check before moving on. Phases 0–4 happen in
`modflow-devtools` (and the `ddl-slice` test harness); Phase 5 updates `flopy4`; Phase 6
releases spec 0.1.0.

### Phase 0: Freeze accretion and settle the boundary

- [x] Mark [flow-model-param.md](flow-model-param.md) superseded and park
      `modflow-devtools#417` (`binding-params`).
- [x] Settle Phase 0 packaging decisions: new `modflow_devtools/spec/` package (clean break from
      `modflow_devtools/dfns/`), separate `formats/mf6_memory/<component>.toml` files, and a single
      `logical/options.toml` catalog for all 224 distinct option names.
- [x] Draft the boundary contract in [boundary-contract.md](boundary-contract.md) listing every
      attribute allowed in `formats/mf6_files/`, `formats/mf6_memory/`, and `logical/`, plus
      cross-layer static validation invariants.
- [ ] Confirm with MF6 / `modflowapi` stakeholders that each consumer's artifact contract in
      [boundary-contract.md](boundary-contract.md#package-layout-and-consumer-matrix) matches
      upstream expectations (`mf6ivar`/IDM → `formats/mf6_files/`; `modflowapi` →
      `formats/mf6_memory/` + `logical/`; `flopy4` → all three layers).

**Exit check:** [boundary-contract.md](boundary-contract.md) reviewed and agreed; ready to begin
Phase 1 in `modflow-devtools`.

### Phase 1: Build the minimal logical core (`logical/`)

- [x] Define Pydantic models in `modflow-devtools` for `simulation.toml`, `roles.toml` and
      `options.toml`.
- [x] Port the hand-labelled option classifications from
      [option-classification.md](option-classification.md) (`logical`, `layout`, `directive`,
      `mixed` + `schema`/`binding` option attributes + derivation stage `constant`/`edit`/`run`)
      into `logical/options.toml`.
- [x] Record the eight variant pairs in `simulation.toml` (`chd`, `drn`, `evt`, `ghb`, `rch`, `riv`,
      `wel`, `spc`).
- [x] Scope option labels by component, with shared options in a common table.
- [x] Write a static cross-layer validator checking that every `hosts` target in `formats/mf6_files/`
      names an entity attribute/arrow in `logical/simulation.toml`, every role impl names a valid
      column or dimension, and every variant pair names valid components.

**Exit check:** All 129 components resolve to a logical description, with no unmapped options in
either the `v2.0.0.dev3` snapshots or the MF6 6.9 DFNs.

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

### Phase 4: Formalize the relational constraint layer (`logical/constraints.sql`)

- [x] Write 46 rules (45 errors, 1 warning) covering:
  - simulation graph checks, cross-component references and roles (exchange models, flow model,
    movers, SPC and SPCA targets, SSM `sources` vs. `fileinput`);
  - `OBS` type, `id`, `id2`, and the target's `BOUNDNAMES`;
  - option coherence, package co-occurrence and consistency (`MVR` with `MVT`/`MVE`, advanced
    transport with its flow package, matching grids across an exchange), and SFR reciprocity and
    acyclicity.
- [x] Seed the tables that come from the spec, run every view in validation, and check that
      component and option names in the SQL exist.
- [x] Run the rules on `modflow6-examples`. Of 197 simulations, one was flagged (0.5%, against a 2%
      limit). `ex-gwt-moc3d-p02tg` gives a three-number cell ID for an observation on a DISV grid.
      MF6 reads two numbers and ignores the third. We keep this an error, since it catches a real
      input mistake.
- [ ] Run the rules on a fresh set of MF6 autotest models. Seven rules had no held-out model with
      the input they check: four on SPC, and one each on SSM package names, CXS and HPC.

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
      lines, strictly local keys) with cached in-memory SQLite evaluation of `constraints.sql` in
      `flopy4/mf6/rules.py` using `SAVEPOINT`/`ROLLBACK TO`, adding all `OBS` checks.
- [x] Wire option labels into:
  - `to_xarray()` / `from_xarray()` (`logical`/`mixed` options in `Dataset.attrs`,
    `layout`/`directive` options in `Dataset.encoding`);
  - `RCH <-> RCHA` and `WEL <-> WELG` conversions in `flopy4/mf6/convert.py`, reporting what
    can't be converted, with verified byte-identical MF6 heads;
  - logical equivalence diffs in `flopy4/mf6/equivalence.py`. A layout option that changes what
    stored values mean, like `K22OVERK`, is compared like a logical option.

**Exit check:** All 241 valid corpus roundtrip models pass Layer 2 validation with zero false
positives; `test106_tsnodata/alt_model` is caught for its real MF6 6.9 invalid OBS type
(`CHD-FLOW`).

### Phase 6: Document, version, and release `modflow_devtools.spec` 0.1.0

- [x] Rewrite `modflow-devtools/docs/md/dfnspec.md` around the three-layer architecture (plain
      language up front, design rationale and formal foundations in an appendix).
- [x] Decouple `modflow_devtools.spec` imports from `modflow_devtools.dfns` and verify wheel
      packaging and multi-consumer readiness (`mf6ivar`/IDM render parity, `modflowapi` memory
      catalog, `flopy4` end-to-end integration).
- [x] Switch `modflow_devtools.spec` layer schema versions from `"2.0.0.dev0"` to `"0.1.0"` (see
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
2. **Versioning (one `0.1.0` -> `1.0.0` for the whole spec):** `logical/`, `formats/mf6_files/`
   and `formats/mf6_memory/` share one SemVer `schema_version` (`CURRENT_SPEC_VERSION`), starting
   at `0.1.0` rather than continuing `2.0.0.devN`. All three come from one DFN corpus, so they
   can't yet change independently. The version is independent of the `modflow-devtools` package
   version and doesn't collide with `modflow_devtools.dfns` (`v2.0.0.dev0`..`v2.0.0.dev3`).
3. **Layer 2 is SQL, run in SQLite.** `flopy4` keeps one in-memory connection and evaluates inside a
   savepoint that it rolls back (`flopy4/mf6/rules.py`). The tables that come from the spec are
   filled from the generated classes, so `flopy4` reads no spec files at run time.
4. **Plain constraint kind names:** rules use self-explanatory kinds (`reference`,
   `option_coherence`, `co_occurrence`, ...) instead of the `K2`..`K10`/`L` handles from
   [constraint-audit.md](constraint-audit.md).
5. **Comparing models:** `options.toml` marks an option that changes what stored values mean
   with `affects_values`, as `K22OVERK` does for `K22`. Comparisons can't ignore such an option, so
   the same model written two ways may be reported as different, which is safer than calling
   different models equal. `affects_values` replaces the derivation stage and the
   `schema`/`binding` option attributes, which no consumer read.
6. **No entity graph in `simulation.toml`:** it holds only model metadata and the variant pairs.
   The simulation graph is described in prose in `dfnspec.md`. The file specs already check that
   `hosts` names sibling columns and that `cellid.model` is `model1` or `model2`, and no consumer
   read the entity tables.
7. **Keep `formats/mf6_memory/`:** `modflowapi` will consume it.

### Path forward

The work is on `layered-spec` in both `wpbonelli/modflow-devtools` and
`wpbonelli/pyphoenix-project`.

1. Open the `modflow-devtools` PR, superseding #417. Review the input-file spec and `hosts` with MF6
   maintainers, and the memory and logical specs with `modflowapi` maintainers.
2. Open the `pyphoenix-project` PR as a draft. It installs `modflow-devtools` from `develop`, so its
   CI fails until the first PR merges.
3. Post the summary to discussion #287.
4. After both merge, in separate PRs:
   - Simplify `flopy4/mf6/rules.py`: drop its hardcoded lists of which rules apply to which package,
     and load the simulation once per write instead of once per package.
   - Run `rcha_to_rch` and `rch_to_rcha` over the corpus models that have `RCHA`.
   - Load the file specs directly, without converting legacy DFNs, once MF6 decides how to ship
     them.
   - Move `mf6ivar`/IDM to `formats/mf6_files/`, and `modflowapi`'s hardcoded `pkgvars` to
     `formats/mf6_memory/` and `logical/`.
   - Add the NetCDF profile when `flopy4`'s xarray work settles it.

### Open question

Should each consumer keep its own code for filling the constraint tables (most of the
730 lines of `flopy4/mf6/rules.py`), or should the spec say which field fills each column?

### What would invalidate this plan

- **Phase 4 unseen-model check fails** if running `constraints.sql` on held-out valid MF6 models produces >2% false alarms that cannot be fixed by correcting overly narrow rules.
- **Multi-consumer adoption stalls** if `mf6ivar` or `modflowapi` require attributes that break the Layer 3a / Layer 3b / Layer 1 boundary rather than extending their respective layer cleanly.
