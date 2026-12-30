# Layered specification boundary contract (Phase 0)

Written 2026-12-28. Defines the exact boundary of every layer in `modflow_devtools/spec/` before
Phase 1 implementation begins. Companion to [layered-spec-plan.md](layered-spec-plan.md).
Terminology follows the [Developer glossary](../../glossary.md).

## Settled decisions

1. **New Python package (`modflow_devtools/spec/`):** Clean break for the three-layer architecture,
   separate from the legacy `modflow_devtools/dfns/` package, with no runtime import dependency on
   `modflow_devtools/dfns/`.
2. **Independent SemVer versioning starting at `0.1.0`:** Each versioned layer (`logical/`,
   `formats/mf6_files/`, `formats/mf6_memory/`) starts at `0.1.0` and promotes to `1.0.0` when
   stable, dropping both the `2.0` prefix and `.devN` suffixes. Only `formats/mf6_files/` has a
   legacy `.dfn` predecessor (which is unversioned); `logical/` and `formats/mf6_memory/`
   have no v1. Starting at `0.1.0` avoids colliding with `modflow_devtools.dfns`
   (`v2.0.0.dev0`..`v2.0.0.dev3`) and decouples schema versions from the `modflow-devtools` package
   version.
3. **Separate runtime memory files (`formats/mf6_memory/<component>.toml`):** Runtime memory
   metadata and `runtime_dims` live in their own files rather than inside input-file DFNs,
   enforcing strict decoupling between file parsing (`mf6ivar`/IDM) and runtime API metadata
   (`modflowapi`/BMI).
4. **Single option catalog (`logical/options.toml`):** Option labels (`logical`, `layout`,
   `directive`, `mixed`), option attributes (`schema`, `binding`), and derivation stages (`none`,
   `constant`, `edit`, `run`) are declared in Layer 1, once under `[common]` for shared options and
   under `[components.<name>]` for a component's own options or overrides, rather than in every
   component's file IDL.
5. **PR #417 (`binding-params`) superseded:** `params`, `File.args`, `ForeignKey.{key, rule,
   param}`, cross-component `KeySet`s, and prose `RULES` do not carry forward into
   `modflow_devtools/spec/`.
6. **Plain constraint category names in Layer 2:** `logical/constraints.sql` uses descriptive kinds
   (`reference`, `option_coherence`, `co_occurrence`, `consistency`, `structural`, `uniqueness`,
   `shape`, `domain`, `conditional`, `layout`) rather than the internal audit codes (`K2`..`K10`,
   `L`) from [constraint-audit.md](constraint-audit.md).
7. **Layer 2 is SQL:** constraints are hand-written SQLite views, not a rule language of our own
   ([why](layered-spec-plan.md#why-sql-for-layer-2)). `flopy4/mf6/rules.py` runs them in one
   in-memory connection, with spec tables filled from its generated classes and no spec files read
   at run time.

## Package layout and consumer matrix

```
modflow_devtools/spec/
├── registry.py                    # Load specs from a local directory or a release
├── logical/                       # Layers 1 and 2: encoding-free model and its constraints
│   ├── simulation.toml            # Entity graph, model metadata, variant pairs
│   ├── roles.toml                 # Role interfaces, key domains, component implementations
│   ├── options.toml               # Option labels, common and per component
│   ├── constraints.sql            # Tables, derived views, rules and their messages
│   └── constraints.py             # Load, seed, validate, evaluate
└── formats/                       # Layer 3: Encoding IDLs & lenses
    ├── mf6_files/                 # Lean per-file DFN IDL (146 component files)
    ├── mf6_memory/                # Runtime Memory Manager / BMI catalog (per-component files)
    └── mf6_netcdf/                # NetCDF / CF / UGRID profile specification
```

| Consumer | Layers read directly | Never needs |
|---|---|---|
| MF6 `mf6ivar` / IDM | `formats/mf6_files/` | `logical/`, `formats/mf6_memory/` |
| `modflowapi` / BMI clients | `formats/mf6_memory/` + `logical/` | `formats/mf6_files/` wire syntax, `logical/constraints.sql` |
| `flopy4` codec & codegen | `formats/mf6_files/` + `logical/` | `formats/mf6_memory/` |
| `flopy4` validators / standalone linters | `logical/` + `formats/mf6_files/` | `formats/mf6_memory/` |
| `flopy4` xarray / NetCDF adapters | `logical/` + `formats/mf6_netcdf/` | `formats/mf6_files/` wire syntax |

---

## Attribute disposition from `v2.0.0.dev3` / PR #417

Every attribute in `modflow_devtools/dfns/schema.py` (PR #417) has exactly one disposition below.
No attribute is silently dropped without a replacement home.

### Component-level attributes

| `v2.0.0.dev3` / PR #417 attribute | Disposition | Home & rationale |
|---|---|---|
| `schema_version`, `name` | Keep | Present in `formats/mf6_files/`, `formats/mf6_memory/`, and `logical/` manifests |
| `type`, `parent`, `ftype`, `multi`, `subtype` | Keep in Layer 3a | `formats/mf6_files/` — drives `ftype` dispatch, `File.component` selectors, `dims.scope`, and `mf6ivar` |
| `dims` (`InputDim`) | Keep in Layer 3a | `formats/mf6_files/` — parse-time array and list dimensions |
| `blocks` (`Block`) | Keep in Layer 3a | `formats/mf6_files/` — file grammar |
| `observations` (`ObservationField`) | Keep wire forms in Layer 3a; semantics in Layer 1–2 | `formats/mf6_files/` holds token wire forms required to parse `utl-obs`; `logical/roles.toml` + `logical/constraints.sql` validate `obstype`, `id`, `id2`, and `BOUNDNAMES` |
| `Model.solution`, `Model.dependent_variable` | **Move to Layer 1** | `logical/simulation.toml` — domain properties of a model type, not name-file syntax |
| `runtime_dims` (`RuntimeDim`) | **Move to Layer 3b** | `formats/mf6_memory/` — runtime-only dimensions; never valid in input-file shapes |
| `memory` (`MemoryVariable`) | **Move to Layer 3b** | `formats/mf6_memory/` — decoupled runtime memory catalog |
| `keys` (`KeySet`) | **Move to Layer 1 & Layer 2** | Role implementations (`mover_provider`, `mover_receiver`, `bound`) move to `logical/roles.toml`; SSM's cross-list mutual exclusion (`sources.pname` vs. `fileinput.pname`) moves to `logical/constraints.sql` |
| `params` (`Param`) | **Delete** | Replaced by Layer 1 entity arrows (`logical/simulation.toml`), `File.hosts`, and Layer 2 rules |

### Block and header attributes

| `v2.0.0.dev3` / PR #417 attribute | Disposition | Home & rationale |
|---|---|---|
| `Block.name`, `Block.fields`, `Block.header`, `Block.write_if_empty` | Keep in Layer 3a | `formats/mf6_files/` |
| `BlockHeader.field` | Keep in Layer 3a | `formats/mf6_files/` |
| `BlockHeader.fill_forward`, `BlockHeader.update` | **Replace in Layer 3a** | Replaced by `persistence` (`"none" \| "replace" \| "per_array" \| "per_setting"`) and `empty_clears: bool` (see Layer 3a contract below) |

### Field-level attributes

| `v2.0.0.dev3` / PR #417 attribute | Disposition | Home & rationale |
|---|---|---|
| `InputFieldBase`: `name`, `longname`, `description`, `optional`, `default`, `developmode`, `netcdf`, `tagged`, `removed`, `deprecated` | Keep in Layer 3a | `formats/mf6_files/` (`netcdf` marks wire support for the MF6 `NETCDF` control record) |
| `InputFieldBase.when` | **Restrict in Layer 3a** | Strictly **local** — may reference only options or dimensions of the same component (no parameters; `gwf-mvr`'s `MODELNAMES` is driven by `owner is Exchange` in Layer 1–2) |
| `Keyword.aliases` | Keep in Layer 3a | `formats/mf6_files/` |
| `String`: `valid`, `case_sensitive`, `time_series`, `dynamic` | Keep in Layer 3a | `formats/mf6_files/` (`dynamic` requires a local `fk`, e.g., `options.auxiliary`) |
| `Integer`: `valid`, `time_series`, `index`, `allow_zero` | Keep in Layer 3a | `formats/mf6_files/` (`allow_zero` requires a local `fk` and `index = true`) |
| `Double`: `time_series` | Keep in Layer 3a | `formats/mf6_files/` |
| `PrimaryKey` (`pk`) | Keep in Layer 3a | Local uniqueness within a list (unscoped or sibling-scoped, e.g., SFR `(ifno, idv)`) |
| `ForeignKey` (`fk`) | **Simplify in Layer 3a** | **Local only:** `{ path = "block.field", scope = "<sibling>" }`. Cross-component `component.block.field`, `key`, `rule`, and `param` move to Layer 1 & Layer 2 |
| `RULES` | **Delete** | Replaced by declarative predicates in `logical/constraints.sql` |
| `CellID.model`, `Array.model` | **Restrict in Layer 3a** | `Literal["model1", "model2"] \| None` — allowed only on the 6 two-model components (`exg-*` spatial exchanges and `gwf-gnc`), resolved against `Exchange.(model1, model2)` |
| `CellID.allow_zero`, `Array.allow_zero` | Keep in Layer 3a | `formats/mf6_files/` |
| `File`: `direction`, `mode_keyword`, `component`, `component_ftype` | Keep in Layer 3a | `formats/mf6_files/` |
| `File.args` | **Delete** | Replaced by `File.hosts` |
| `File.hosts` *(new)* | **Add to Layer 3a** | `dict[str, str] \| None` — maps child logical attributes/arrows to sibling columns on the parent binding row |
| `Array`: `dtype`, `shape`, `time_series`, `layered`, `index` | Keep in Layer 3a | `formats/mf6_files/` (`fk` on `Array` restricted to local `block.field`) |
| `Record.fields`, `Union.arms`, `List.{item, shape}` | Keep in Layer 3a | `formats/mf6_files/` |

---

## Layer 1 contract: `logical/`

Layer 1 defines **what a MODFLOW 6 simulation is**, independent of input-file syntax, memory
layout, or NetCDF profile.

### `logical/simulation.toml`

Declares the top-level entity graph (an attributed relational schema):

- **`entities.<name>`**: `singleton: bool`, `owner: str | list[str]`, `key: str | { column, scope }`,
  `arrows: dict[str, str]` (typed foreign keys to other entities, including `set<entity>` for
  `Solution.models`), and `attrs: dict[str, str]` (scalar entity attributes).
- Core entities: `simulation`, `tdis`, `model`, `exchange`, `solution`, `package`, `spc`, `table`.
- **`models.<name>`**: per-model-type logical metadata moved out of file IDLs (`solution`,
  `dependent_variable`, valid discretization components).
- **`variants.<name>`**: pairs an array-based component with its list-based `base` and names the
  layout `option` that selects it (`readasarrays` or `readarraygrid`). There are eight.

### `logical/roles.toml`

Declares cross-component role interfaces and each component's implementation of them:

- **`roles.<name>`**: `key_kind` (`"index" | "pk" | "ncpl_align"`), optional
  `gate_option` (e.g., `"mover"`), and description.
- Standard roles: `mover_provider`, `mover_receiver`, `bound`, `layer_array_bound`. Observable
  components are the ones whose file spec has `[observations]`.
- **`implementations.<role>.<component>`**: maps each participating component to its key source
  (`"block.field"`, `"<=dim"`, or `"ncpl"`), plus any component-specific gate
  override.

### `logical/options.toml`

Classification of every option, from [option-classification.md](option-classification.md). Lookup
checks the component, then its variant base, then `[common]`:

- **`label`**: `"logical" | "layout" | "directive" | "mixed"` (renames the research CSV's
  `"output"` category to the glossary term `"directive"`).
- **`attributes`**: subset of `["schema", "binding"]` (renames the research CSV's `"tags"`).
- **`stage`**: `"none" | "constant" | "edit" | "run"` (maps CSV `"none"` → `"none"`, splits CSV
  `"static"` into `"constant"` for pure scale factors/presets vs. `"edit"` for cross-component
  static derivations such as `STORAGECOEFFICIENT` and `K22OVERK`, and maps CSV `"dynamic"` →
  `"run"`). A layout option whose stage isn't `none` changes what stored values mean.

### Default projection

Every component takes its logical structure from its file spec, dropping `directive` options and
layout options. A variant shares its base's logical structure.

---

## Layer 2 contract: `logical/constraints.sql`

Layer 2 expresses cross-component relations and simulation-wide constraints as SQLite tables and
views:

- **Spec tables**, filled from Layer 1 and Layer 3a: model types and their grids, exchange types,
  role implementations, observation forms, and advanced transport pairings.
- **Instance tables**, filled by each consumer from its own objects: models, exchanges, packages,
  options, dimensions, and the few list columns the rules read.
- **Derived views** such as `flow_model`, `mvr_model` and `mover_enabled`.
- **Violation views**, named `err_*` or `warn_*`, returning the rows that break a rule. Each has a
  severity, kind and message template in `rule_meta`.

Tables are `STRICT`, and text columns compare without case, as MF6 does. Recursive queries are
allowed for graph checks such as SFR acyclicity.

Not allowed in Layer 2:

- user-defined functions, or anything that needs more than stock SQLite;
- file-syntax details (`tagged`, `FILEIN`, control records);
- per-cell array checks (`TOP > BOT`, inactive cells), which would need a row per cell;
- geometry (point-in-cell, vertex winding) and run-time state.

The last two belong in named Python checks in `flopy4`.

### Boundary with Layer 3a

| Constraint kind | Home |
|---|---|
| Local `pk` (unscoped or sibling-scoped), local `fk` (`block.field`), local `when`, `shape`, `valid` enums, single-field numeric bounds (optional future `min`/`max`) | `formats/mf6_files/` |
| Cross-component FKs (`flow_model`, `mvr_model`, `apt_paired`, `gwfmodelname1/2`, `flow_package_name`, `utl-hpc` partitions), role membership (`mover_provider`, `mover_receiver`, `bound`, `layer_array_bound`), `OBS` dispatch & `BOUNDNAMES`, SSM `sources` vs. `fileinput` mutual exclusion, K5 option conflicts/requires, K8 co-occurrence (`MVR ⇒ MVT`, `LKT ⇒ LAK`, exchange grid match), K10 relational & recursive checks (SFR reciprocity and acyclicity) | `logical/constraints.sql` |
| Per-cell array, geometry and runtime-only checks | Named Python checks |

---

## Layer 3a contract: `formats/mf6_files/`

Layer 3a is a **lean per-file encoding IDL** for MF6 ASCII/binary input files (`mf6ivar`, IDM, and
`flopy4` codec/codegen).

### Parse-time cross-file invariant

Across all 146 MF6 components, a sequential file parser reading `formats/mf6_files/` needs **only
three** facts from outside the current file:

1. **Dimensions (`dims.scope`):** `simulation`-scoped (`nper`) and `model`-scoped grid dimensions
   (`nlay`, `nrow`, `ncol`, `ncpl`, `nodes`, `ncelldim`, `nvert`) plus parent-component dims for
   subpackages.
2. **Two-model cell IDs (`cellid.model`):** `"model1" | "model2"` on the 6 two-model components
   (`exg-gwfgwf`, `exg-gwtgwt`, `exg-gwegwe`, `exg-chfgwf`, `exg-olfgwf`, and `gwf-gnc`), resolved
   against `Exchange.(model1, model2)` (or the owning model when `gwf-gnc` is bound under a
   `Model`).
3. **Target `[observations]` wire forms:** When parsing `utl-obs`, the owning component's
   `observations` table determines whether `id`/`id2` are parsed as `cellid`, `integer`, or
   `string`.

No other cross-component reference is needed to parse bytes or tokens into structured data.

### Parent-hosted fields (`File.hosts`)

Every case where MF6 serializes a child entity's logical attributes or graph arrows on a parent
binding row is declared with `hosts = { <child_logical_attr> = "<sibling_field>" }`:

| Parent component | Block & binding file field | `hosts` mapping | Child logical entity |
|---|---|---|---|
| `sim-nam` | `models.models.fname` | `{ name = "mname" }` | `model` |
| `sim-nam` | `exchanges.exchanges.exgfile` | `{ model1 = "exgmnamea", model2 = "exgmnameb" }` | `exchange` |
| `sim-nam` | `solutiongroup.solutiongroup.slnfname` | `{ models = "slnmnames" }` | `solution` |
| `*-nam` (7 model types) | `packages.packages.fname` | `{ name = "pname" }` | `package` |
| `gwt-ssm`, `gwe-ssm` | `fileinput.fileinput.spc6_filename` | `{ flow_package = "pname", mixed = "mixed" }` | `spc` |
| `gwf-lak` | `tables.tables.tab6_filename` | `{ feature = "ifno" }` | `table` |
| `gwf-sfr` | `crosssections.crosssections.tab6_filename`, `period` `crosssection` arm | `{ feature = "ifno" }` | `table` |

### Period persistence on `BlockHeader`

Replaces boolean `fill_forward` and optional `update` with explicit semantics aligned with
[representation.md](../xarray/representation.md#how-periods-persist):

| `persistence` | `empty_clears` | Meaning of a present block | Omitted period | MF6 examples |
|---|---|---|---|---|
| `"none"` *(default)* | `false` | Independent occurrence; no state carried forward | No active data | `sim-nam` `solutiongroup` |
| `"replace"` | `true` | Replaces all entries from prior period | Carries forward prior period | List stress packages (`CHD`, `WEL`, ...), `MVR` |
| `"per_array"` | `false` | Replaces named arrays; omitted arrays retained | Carries forward prior period | Layer-array packages (`RCHA`, `EVTA`, `SPCA`) |
| `"per_array"` | `true` | Replaces named arrays; omitted arrays retained by active-cell position; empty block clears all | Carries forward prior period | Grid-array packages (`CHDG`, `WELG`, ...) |
| `"per_setting"` | `false` | Updates only named feature settings; all others retained | Carries forward prior period | Advanced packages (`SFR`, `LAK`, `MAW`, `UZF`) |

*(If MF6 changes array stress blocks to full replacement in a future release, the corresponding
component files simply switch from `"per_array"` to `"replace"` with no schema change.)*

---

## Layer 3b contract: `formats/mf6_memory/`

Each component with runtime Memory Manager variables has a separate file
`formats/mf6_memory/<component>.toml`.

### Allowed attributes

- **Top-level:** `schema_version`, `component` (must match a component in `formats/mf6_files/`),
  `runtime_dims: dict[str, RuntimeDim]` (`set_in: _Hook`, `scope: "component" | "model" |
  "simulation"`), and `variables: dict[str, MemoryVariable]`.
- **`MemoryVariable`** (`MemoryScalar` / `MemoryArray`):
  - Wire/runtime shape: `type` (`"integer" | "double" | "string" | "logical" | "array"`), `dtype`
    (for arrays), `shape: list[str]` (may reference both `InputDim` and `RuntimeDim`).
  - Lifecycle & mutability: `set_in: _Hook | list[_Hook] | None`, `readonly: bool`,
    `settable: bool | None` (distinguishes writable API parameters from internal scratch buffers
    where `readonly = false` alone is ambiguous).
  - Logical alignment:
    - `logical_source: str | list[str] | None` — maps the runtime variable to its Layer 1 logical
      quantity or table column(s) (fixing unmapped `bound`, `nodelist`, and `RCHA` arrays);
    - `file_source: str | list[str] | None` — optional direct input-file field name(s) when
      mapping to a directive or file-only flag;
    - `encoding_flags: list[str] | None` — layout options whose active state changes how the
      stored runtime value is interpreted (e.g., `["k22overk"]` on `npf.k22`,
      `["storagecoefficient"]` on `sto.ss`).
  - Output metadata: `description`, `budget`, `output`, `obs_type`.

---

## Layer 3c contract: `formats/mf6_netcdf/`

Specifies the NetCDF / CF / UGRID serialization profiles over Layer 1 (grouped archive vs.
ungrouped MF6 NetCDF flattening, dimension naming, `grid_mapping`, and fill values), following
[representation.md](../xarray/representation.md). Input-file DFNs retain only the single wire flag
`InputFieldBase.netcdf: bool` indicating whether MF6's input parser accepts the `NETCDF` control
record for that array.

---

## Cross-layer static validation invariants

`modflow_devtools.spec` validates the entire specification at load time and fails fast on any
violation:

1. **File IDL self-containment:** No `params`, `args`, `keys`, `memory`, `runtime_dims`, `RULES`,
   or cross-component `fk` paths appear anywhere in `formats/mf6_files/`.
2. **Option completeness:** Every field in every `options` block across all 146
   `formats/mf6_files/*.toml` files has an entry in `logical/options.toml` (zero unmapped options).
3. **`hosts` soundness:** Every `hosts` value names a sibling field in the same binding record,
   and every `hosts` key names an attribute or arrow on the target entity in
   `logical/simulation.toml`.
4. **Two-model `cellid.model` soundness:** `model` is only `"model1"` or `"model2"` and only
   appears on components whose owning entity is `exchange` (or `gwf-gnc`, which can sit under
   `exchange` or `model`).
5. **Role & variant soundness:** Every role implementation in `logical/roles.toml` names a valid
   local `pk`, dimension, or `ncpl`, and every pair in `[variants]` names existing components and an
   option the variant accepts.
6. **Constraint checking:** Every view in `logical/constraints.sql` runs, every rule has metadata
   whose message columns exist, and every component and option name in the SQL is in the file specs.
7. **Memory alignment:** Every `formats/mf6_memory/<comp>.toml` matches a component in
   `formats/mf6_files/`, every `shape` dim resolves in `InputDim | RuntimeDim`, and every
   `encoding_flags` entry names a `"layout"` (or `"mixed"`) option in `logical/options.toml`.
8. **`mf6ivar` invariance:** Rendering input-file blocks from `formats/mf6_files/` produces
   identical MF6IO templates to `v2.0.0.dev3`.
