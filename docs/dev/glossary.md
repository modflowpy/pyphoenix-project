# Developer glossary

This page defines the architecture, specification, and design-doc terminology
used by FloPy 4 contributors. For user-facing MODFLOW 6 and FloPy 4 concepts,
see [Concepts and terminology](../concepts.md). For contributor writing and
naming guidelines, see `AGENTS.md`.

## Naming precedence

When naming a concept or identifier in code or design notes, prefer in order:

1. **MODFLOW 6 (`mf6io`) and DFN terms** — users and developers read `mf6io`.
2. **Domain standards** (`numpy`, `xarray`, `dask`, `pandas`, CF, UGRID, SQL) at
   the relevant boundary.
3. **Established theory terms** (from programming-language or database theory)
   in design documents only, not in user-facing guides.
4. **A new term**, only when none of the above fit, and defined on this page.

In design notes, lead with a plain statement and introduce a theory term once in
parentheses when it clarifies a design question.

## Core developer glossary

| Term | Meaning | MODFLOW 6 | FloPy 3 | Prior art / theory |
| --- | --- | --- | --- | --- |
| **DFN** | Definition file specifying the blocks and variables of one MODFLOW 6 input file type (e.g. `gwf-wel`) | DFN | DFN | |
| **component** | A node in the simulation tree; each component class corresponds to one DFN | Differs: in IDM, `component` is `GWF` and `subcomponent` is `RCHA`; `SPC` is the "Stress Package Component" | | |
| **`WorkspaceComponent`** | A component that owns a workspace directory (`Simulation` or a standalone `Model`; a model attached to a simulation shares the simulation's workspace) | | | |
| **field** | An attribute on an `attrs` component class or a variable entry in a DFN. For a physical property spread across grid cells, use "gridded quantity". | variable | variable | |
| **`ftype`** | FloPy 4's unified attribute for a component's MODFLOW 6 file type | `ftype`, `mtype`, `exgtype`, `slntype` | | |
| **`bound`** | Key role for a package whose rows define boundary entries. In prose, use "feature", "list entry", or "grid entry". | `bound`, `nbound` in Fortran source | | |
| **binding** | A row or option in one input file that attaches another component to the simulation (e.g. a `PACKAGES` row or `OBS6 FILEIN`) | | | |
| **binding arguments** | Context supplied by the binding rather than the bound file itself, such as the two models connected by an exchange | | | |
| **parent-hosted field** (`hosts`) | A logical attribute or graph arrow of a child component that MODFLOW 6 serializes on a parent file's binding row (e.g. `Exchange.model1`/`model2` on `sim-nam` `EXCHANGES`, `Spc.flow_package` on `ssm` `FILEINPUT`) | | | layout lens |
| **layout** | How a MODFLOW 6 input file serializes data: blocks, keywords, list vs. array input form, control records (`CONSTANT`, `INTERNAL`, `OPEN/CLOSE`), `LAYERED`, and scale factors | | | physical schema |
| **logical** | The underlying model data independent of serialization: tables, columns, keys, and settings that affect what MODFLOW 6 computes | | | logical schema, ACSet |
| **encoding IDL** | A per-format interface definition specifying wire or memory layout and lenses to the logical schema (input files, runtime memory, NetCDF profile) | DFN | DFN | IDL |
| **relational rule** | A declarative cross-component derived relation or validity invariant over the logical schema (authored in a non-Turing-complete Datalog subset and compilable to SQL views or Python checks) | | | Datalog |
| **runtime memory** | MODFLOW 6's internal runtime variables, as listed in the DFN `[memory]` catalog. This is a distinct level from the logical schema. | memory | | |
| **option label** | Classification of a DFN option: **layout** (re-encoding data preserves model results), **logical** (describes model physics or structure), **directive** (controls execution, output, or checks only), or **mixed** (only CSUB's `HEAD_BASED`) | | | |
| **`schema` option** | An option that determines which logical columns or tables exist, or what other components may reference (`AUXILIARY`, `BOUNDNAMES`, `SORPTION`). Carried as an attribute separate from the option label. | | | row polymorphism, dependent record |
| **layout preservation** | Design rule that the object model retains input as provided (including file layout), while logical forms are computed as views | | | concrete vs. abstract syntax (analogy) |
| **view** | Data derived from held component state rather than stored redundantly; specify whether a view is read-only or bidirectional | | | external schema |
| **lens** | Bidirectional mapping between a file layout and a logical relation, with `get` (read view), `put` (write back edits), and a **complement** (layout state not present in the view). A lens is **partial** when some logical inputs have no representation in that layout (for example, multiple `RCH` entries in one column under `RCHA`). | | | lens (bidirectional programming) |
| **observation** | Criterion defining logical equivalence: simulation results, valid cross-component references, metadata preserved across conversion, and results after permitted edits | | | observational equivalence |
| **stage** | Point at which a derived quantity is fixed: **constant** (scale factors), **edit** (`STORAGECOEFFICIENT`, safe to evaluate at write time), or **run** (`AUXMULTNAME`, TS, TAS). Use "fixed at" rather than "bound at" to avoid confusion with component bindings. | | | binding-time analysis |
| **snapshot**, **delta** | Semantics of period blocks: a list-based period block is a snapshot that replaces all previous entries, whereas an advanced-package period block is a delta updating only named settings | | | step function at change points |
| **sparse table** | Union-record rows interpreted as a single logical row per feature (for example, `1 STATUS INACTIVE` and `1 RATE 0.1`) | keystring | | entity-attribute-value |
| **representation** | FloPy 4's xarray data model for a simulation; file formats and external library conventions act as adapters over it | | | |
| **NetCDF profile** | One concrete NetCDF serialization of the representation: **grouped archive** (one group per component, not read by MF6) vs. **MF6 NetCDF** (ungrouped, read by MF6) | | | |
| **type tag** | Metadata attribute identifying the component class represented by an exported xarray node | | | |
| **discriminator** | Token or option selecting among variants, such as a union row's leading keyword or `READASARRAYS` selecting `Rcha` | | | sum type with arms |
| **key domain** | Valid value set for a key column, such as `<=maxbound` | | | bounded index |
| **sync** | `flopy4 mf6 sync`, which regenerates component classes from a MODFLOW 6 version's DFNs. The **sync contract** (`_contract.py`) records the version, DFN commit, and generated file list. | | `flopy.mf6.utils.generate_classes` | |

## One word, one sense

Several terms have historically carried multiple meanings across design notes.
Use each bare word only in its primary sense, and use the qualified term for
the remaining senses:

| Word | Bare meaning | Use instead for other senses |
| --- | --- | --- |
| **layout** | MODFLOW 6 file layout | "NetCDF profile", "cell indexing", "row format", "memory arrangement" |
| **package** | A MODFLOW 6 package | `mf6xr` (working name) for the planned standalone Python package |
| **spec** | Do not use bare | "DFN spec", "representation spec" |
| **view** | Computed from held component data | "SQL view", "row proxy" (for a row wrapper over `ItemTable`) |
| **context** | Do not use bare | "binding arguments", `WorkspaceComponent`, `RowContext`, "memory context" |
| **rule** | Do not use bare | "named rule" (in a legacy DFN), "relational rule" (in Datalog), "layout preservation", "rewrite rule" (in the codemod), "constraint" (validity requirement on a simulation) |
| **tag** | Do not use bare | "tagged" (DFN key), "type tag", "discriminator", "option attribute" (for `binding` and `schema`) |
| **contract** | Do not use bare | "sync contract", "data contract", "import-linter contract", "input constraints" |
| **schema** | Do not use bare | "DFN schema version", "`schema` option", "representation" (for xarray export), "database schema" |
| **level** | Layout, logical, or runtime | "site" (for where a discriminator appears) |
| **dynamic** | The DFN `dynamic` key (keyword whose value comes from its `fk`) | Stage terms (`constant`, `edit`, `run`) for derivations |
| **kind** | Always qualify | "key domain", "constraint kind", "lens kind" |
| **field** | An `attrs` or DFN field | "gridded quantity" |
| **layered** | The MODFLOW 6 `LAYERED` keyword | "cell indexing" (for layered vs. flat array shapes) |
| **row, entry** | Row for tables; entry for a MODFLOW 6 boundary row (matching `mf6io`) | Keep `Item` and `Record` for class names; use "control record" for array/list headers |
| **fill forward** | Carrying forward the previous period's data when a stress period has no `PERIOD` block | Use "replace" or "update" for what a present `PERIOD` block does |

## Equivalence criteria

Use the specific equivalence level when describing a test, comparison, or
release gate:

| Term | Holds when |
| --- | --- |
| **object-equal** | `==` holds on FloPy 4 component instances |
| **text-equal** | Serialized files have identical bytes (optionally ignoring whitespace) |
| **layout-equal** | Blocks, options, control records, and external-file choices match |
| **logically equal** | Data match after normalizing by option labels |
| **result-equal** | MODFLOW 6 heads and budgets agree within a stated tolerance |

Avoid using "round trip" unqualified, as it can refer either to
load → write → reload or to load → write → run → compare results. State which
check is meant.

## Type-system vocabulary

The DFN specification design docs use established type-theory and database
terms to classify variation in MODFLOW 6 inputs:

| Construct | MODFLOW 6 example | Theory term |
| --- | --- | --- |
| Reference whose target depends on another column's value | `MVR` `(pname1, id1)` | dependent pair |
| Component whose schema depends on its binding | `SPC` target flow package | dependent function, ML functor |
| Array shape parameterized by grid dimensions | `griddata` arrays | shape polymorphism |
| Generic wrapper over a value type | Periodic data, scalar or time-series name | parametric type constructor |
| Accepting multiple input representations for one field | Row provided as tuple or dict | coercion |
| Numeric domain restriction | `k > 0` | refinement type |
| Distinct missing-value semantics | Inapplicable vs. omitted value | Codd's marks |

## Developer acronyms

| Acronym | Meaning |
| --- | --- |
| **DFN** | Definition file |
| **IDM** | MODFLOW 6 Input Data Model, which loads input files into runtime memory |
| **MVP, MMP, GA** | Minimum Viable Product, Minimum Marketable Product, General Availability ([roadmap](map.md)) |
| **SRS, SDD** | [Software Requirements Specification](srs.md) and [Software Design Description](sdd.md) |
| **BMI, XMI** | Basic Model Interface and MODFLOW 6's extended interface |

## Project shorthand

| Term | Meaning |
| --- | --- |
| **`flopy4`** | The Python package in this repository (code name `pyphoenix`) |
| **FloPy 4** | The product specified by the [SRS](srs.md) and [SDD](sdd.md) |
| **flopy 4.x** | The FloPy release series that `flopy4` will merge into |
| **flopy3** | FloPy 3.x, including its existing `flopy.mf6` implementation |
| **legacy engine** | FloPy 3's MF6 data layer if retained as a frozen `flopy.mf6.legacy` namespace (decision open) |
| **compat layer** | Thin compatibility shim keeping common FloPy 3 idioms working on the new engine in 4.x |
| **`Legacy`** | Annotation marking a FloPy 3 constructor keyword accepted with a deprecation warning |
| **codemod** | Planned `flopy4 migrate` command that statically rewrites FloPy 3 code |
| **registry corpus** | MODFLOW 6 models in `modflow-devtools`' registry used for corpus testing |
| **Tiers A–E** | Integration test tiers for 4.x: A (shared code), B (legacy engine internals), C (compat scoreboard), D (new engine), E (engine equivalence) |
| **scoreboard** | Tier C diagnostic tracking how many FloPy 3 tests and MF6 autotests pass on the compat layer (informational, non-gating) |
| **Tracks A–G** | Workstreams in the [MMP plan](mmp-plan.md): engine correctness, API decisions, data and xarray, docs, migration, 3.x prep, and packaging |
| **dev3** | DFN schema version `2.0.0.dev3` in `modflow-devtools` |
| **materialize** | Ambiguous without context: in benchmarks, reading all lazily deferred data; in design docs, eagerly computing and storing a derived view. Specify which. |
| **FUNC-*n*, NFR-*n*, SYS-*n*** | Requirement IDs in the [SRS](srs.md) |
| **Planned xarray API names** | Design docs refer to planned `to_xarray()` returning a `DataTree` for every component and `dense()` on the `grid` accessor; in current code, `Package.to_xarray()` returns a `Dataset` and list packages default to dense output. |
