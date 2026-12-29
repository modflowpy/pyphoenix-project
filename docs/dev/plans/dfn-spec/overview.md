# The MF6 input spec: layers, polymorphism and bindings

Research on whether the DFN spec should describe MF6 input at two levels,
logical and layout, and what that means for flopy4 ([discussion
#287][d287]). This is the research entry point: it defines the vocabulary
the other docs in this folder use, states the hypotheses (H1–H5) and the
empirical evidence from Steps 1–4, and links to the active phased
architecture plan in [layered-spec-plan.md](layered-spec-plan.md).
[layout-logical-decisions.md](layout-logical-decisions.md) applies the
layout/logical rule to specific flopy4 issues.

| Doc | What it is |
|---|---|
| this one | concepts, hypotheses, empirical evidence, research plan |
| [layered-spec-plan.md](layered-spec-plan.md) | **active architecture & execution plan:** logical schema graph, Datalog relational rules, and lean encoding IDLs (`hosts`), superseding devtools #417 |
| [factoring.md](factoring.md) | the design rule: where a constraint or format fact belongs across the layers, classes, and codec |
| [option-classification.md](option-classification.md) | every DFN option labelled layout, logical, directive, or mixed |
| [constraint-audit.md](constraint-audit.md) | the kinds of constraint a valid simulation must satisfy, and where each is enforced |
| [dfn-gaps.md](dfn-gaps.md) | what those two studies found missing from the DFNs and the memory catalog, for MF6 and devtools developers |
| [layout-logical-decisions.md](layout-logical-decisions.md) | the rule applied to open MMP issues (#226, #229, #259, #345, #523) |
| [schema-polymorphism.md](schema-polymorphism.md) | how #287's variants relate to devtools' component key roles |
| [ddl-export.md](ddl-export.md) | completed: ran the DDL slice's rules on 260 corpus models and 49 built models |
| [ddl-next-steps.md](ddl-next-steps.md) | post-DDL findings and follow-ups; remaining items folded into [layered-spec-plan.md](layered-spec-plan.md) |
| [binding-navigation.md](binding-navigation.md) | flopy4 navigation, validation, and `RCHA ↔ RCH` conversion (Phase 5 of the layered plan) |
| `data/` | scripts and CSVs behind the two studies |

[d287]: https://github.com/modflowpy/pyphoenix-project/discussions/287

## Where this comes from

Two threads met here.

- **Schema polymorphism (#287).** Some MF6 concepts come in several forms:
  RCH or RCHA, a structured grid or a UGRID mesh, ASCII arrays or NetCDF
  variables. #287 asked how the spec and flopy4 should represent that.
- **Polymorphic references.** Adding primary and foreign key metadata to
  the DFNs (modflow-devtools #405, #406, #407; flopy4 #535) ran into
  references whose target type varies. An MVR row points at a row in
  *whichever* package `pname1` names: WEL, LAK, SFR and so on.

Putting both in one picture raised a bigger question: should the DFN spec
describe MF6 input at two levels, a **logical** one (tables, columns, keys)
and a **layout** one (how the text format writes them down)? Much of what
#287 calls polymorphism turns out to be a layout difference. The rest of
this doc builds that case and says how we're testing it.

## Concepts

### Components and bindings

A **component** is one DFN, which is one kind of input file: `gwf-wel`,
`utl-spc`, `sim-nam`.

A **binding** is the row in another file that attaches a component to the
simulation. Examples:

- a `PACKAGES` row in a model name file (`WEL6 model.wel wel-1`);
- a `MODELS` or `EXCHANGES` row in the simulation name file;
- an SSM `FILEINPUT` row naming an SPC file and the flow package it
  applies to;
- a package's `OBS6 FILEIN`, `TS6 FILEIN` or `TAS6 FILEIN` option.

The **binding arguments** are what the binding row knows and the file itself
doesn't: which model the package is in, which two models an exchange
connects, which flow package an SPC file belongs to. Many MF6 rules depend
on them. An exchange's mover file, for example, may refer only to the
exchange's two models.

### Three levels

MF6 input can be described at three levels:

| Level | What it is | Specified by today |
|---|---|---|
| **layout** | how the file writes things down: blocks, keywords, arrays vs. lists, `CONSTANT`/`INTERNAL`/`OPEN/CLOSE`, `LAYERED`, unit factors | the DFNs |
| **logical** | what the data is: tables, columns, keys, and the settings that change what the model computes | nothing |
| **runtime memory** | MF6's own variables (`bound`, `nodelist`, `hcof`, ...) | the DFN `[memory]` catalog (schema v2.0.0.dev3) |

There's also an **input memory** level between layout and runtime: the
`__INPUT__` memory context that IDM fills, which mirrors the file's fields.

Runtime memory is not the logical level. It holds solver artefacts
(`hcof`, `rhs`), reduced node numbers and `maxbound`-sized arrays, and its
own layout has changed without any input change (MF6 6.4.3 split `BOUND`
into per-column arrays). It's one more layout. We find the logical level
by asking what file input and runtime memory both preserve.

Example: RCH (list input) and RCHA (array input, `READASARRAYS`) are two
layouts of one logical relation, a recharge rate per cell per period. MF6's
memory catalog agrees: both declare the same runtime variables
(`nodelist`, `bound`, `auxvar`, `hcof`, `rhs`, ...).

### Lenses

A **lens** is the mapping between a layout and the logical relation: how
to read the logical content out of a file, and how to write it back. The
term comes from bidirectional programming.

A lens is **partial** if some logical content has no image in that layout.
RCHA → RCH always works: each vertical column's rate becomes an entry in
the `irch` layer. RCH → RCHA works only when each vertical column has at
most one entry, all in one layer, with no boundnames, no per-entry aux the
array can't hold, and nothing referring to bound numbers. An empty RCH block
maps to an explicit zero array, since an empty RCHA block would retain the
previous rates. EVT → EVTA also needs `NSEG = 1` and no
`SURF_RATE_SPECIFIED`, which MF6 enforces (`gwf-evt.f90:202, 291`).

The option classification found four kinds of lens:

| Kind | Re-encoding needs | Examples |
|---|---|---|
| syntactic | the file alone | `NC_FILERECORD`, `MODELNAMES`, `COMPLEXITY` |
| cross-component | other components' data | `K22OVERK` (needs the TVK schedule), `STORAGECOEFFICIENT` (needs cell thickness) |
| computed | a model calculation | CSUB `SPECIFIED_INITIAL_*` (initial effective stress from STRT, TOP/BOT and geostatic load) |
| partial | a domain restriction | `READASARRAYS`, `READARRAYGRID`, `FLOW_REDUCTION_LENGTH` |

The memory catalog's `source` key (`nodelist.source = "cellid"` in RCH) is
a lens written down. In RCHA, `nodelist` and `bound` have no `source`,
because the array-to-list mapping can't be written as a field list. Those
missing `source` expressions are exactly the partial lenses.

### Option labels

Every option in the DFNs has been labelled
([option-classification.md](option-classification.md)):

- **layout**: an encoding choice. Toggle the option, re-encode the data to
  match, and the model is unchanged (the **re-encoding test**).
  `READASARRAYS`, `STORAGECOEFFICIENT`.
- **logical**: describes the model. Settings, column declarations, what
  other components can refer to, references, descriptive metadata. `MOVER`, `XT3D`,
  `BOUNDNAMES`, `XORIGIN`.
- **output**: a run directive. Changes only what's printed, saved or
  checked. `PRINT_INPUT`, `SAVE_FLOWS`, `MAXERRORS`.
- **mixed**: partly layout, partly not. Only one exists (CSUB
  `HEAD_BASED`).

Two optional tags:

- **`binding`**: the option attaches or names another component
  (`OBS6 FILEIN`, `TS6 FILEIN`, `FLOW_PACKAGE_NAME`).
- **`schema`**: the option decides which logical columns or tables exist,
  or what other components can refer to. `AUXILIARY` adds columns,
  `BOUNDNAMES` adds a name column other components can refer to,
  `SORPTION` decides which arrays exist.

And a second axis, **derivation**, for options that declare a rule
("this quantity is computed from those"):

- **none**: no rule.
- **static**: every input to the rule is fixed once written, so computing
  the result once loses nothing. `STORAGECOEFFICIENT` divides by cell
  thickness, which doesn't change.
- **dynamic**: an input can change during the run (a time series, TVK,
  simulated state), and MF6 re-evaluates the rule each time.
  `AUXMULTNAME` multiplies by an aux column that may be a time series.

No layout option is dynamic. A dynamic derivation is model content, so it
belongs at the logical level, and an editing tool like flopy4 should keep
the rule rather than its result.

### Configuration vs. data

A second split crosses the first. **Configuration** is options and
dimensions, which map to a database schema. **Data** is arrays and rows,
which map to table contents. The awkward cases sit where the two meet:
`MAXBOUND` and `NODES` are configuration derived from data, and `IDOMAIN`
is data that acts as structure.

### Three kinds of polymorphism

Polymorphism means one position (a field, a slot, a reference) can hold or
point at things of more than one type. MF6 input has three kinds.

**Sum types (variants).** One concept takes one of a closed set of forms,
and a tag says which: RCH or RCHA, chosen by `READASARRAYS`; an SFR period
row that sets `STATUS` or `RATE` or `DIVERSION`, chosen by the keyword. In
Python, a discriminated union.

**Interfaces (roles).** A reference whose target type isn't fixed, only
what the target must be able to do. MVR's `(pname1, id1)` points at a
package and a number in it; WEL, LAK and SFR can all be targets, and each
says what `id1` numbers (a bound for WEL, an outlet for LAK, a reach for
SFR). The set is open: a new mover-capable package joins without changing
MVR. In Python, a Protocol or a registry from role to implementers.

The spec expresses roles today. A target declares the roles it plays and
its key in each:

```toml
# gwf-lak
[keys]
mover_provider = "outlets.outletno"
mover_receiver = "packagedata.ifno"

# gwf-wel, and the other standard boundary packages
[keys]
mover_provider = "<=maxbound"
bound = "<=maxbound"
```

and a foreign key names the role instead of a target path:

```toml
# gwf-mvr period id1 / id2
fk = { scope = "pname1", key = "mover_provider" }
fk = { scope = "pname2", key = "mover_receiver" }
```

SPC's `bndno` shows why the role matters. It means "boundary *n* of the
flow package this SPC file applies to", and what a boundary is depends
entirely on the target: the *n*th entry in that period for WEL, reach *n*
for SFR, connection *n* for LAK.

**Parameters.** A reference can also be fixed in type but vary in *where
to look*. Exchange MVR's `mname1` must be one of the exchange's two models;
SSM's `pname` must be a package of the paired flow model. The answer
depends on the binding arguments, not the file. The spec handles these today
with named **rules** on the foreign key, defined in prose and implemented
by consumers:

| Rule | Used by | Meaning |
|---|---|---|
| `exchange_models` | MVR `mname`, `mname1`/`mname2` | one of the two models of the exchange that binds this mover |
| `flow_model` | SSM `pname` | a package of the flow model the GWF-GWT/GWE exchange pairs with this transport model |
| `ssm_package` | SPC `bndno` (with role `bound`) | a bound of the flow package named by the SSM row that binds this SPC file |
| `mover_enabled` | MVR `packages.pname` | the named package has `MOVER` set (#407 replaces this with `when` on the key set) |

Hypothesis 3 below says most rules are really parameters of the component,
filled in by its binding.

### What can be referred to

MF6 has three input forms: list-based, layer array-based (`READASARRAYS`)
and grid array-based (`READARRAYGRID`). The split isn't about what the data
means, since a WEL row and a WELG cell can state the same stress. It's about
how other input can address it:

| Input | Addressed by | Stable across periods? | Examples |
|---|---|---|---|
| **feature** | a number declared in PACKAGEDATA (`ifno`) | yes | SFR reach, LAK lake, MAW well, UZF cell |
| **entry, list-based** | position in the period's block | no | WEL, DRN, RIV, GHB, CHD, RCH, EVT |
| **entry, grid array-based** | position among the block's non-DNODATA cells, in node order | no | WELG, DRNG, RIVG, GHBG, CHDG |
| **layer array** | no per-element address; whole arrays aligned on `ncpl` | n/a | RCHA, EVTA |

Features "are defined once at the beginning of the simulation", but "the
order of boundaries may change between stress periods" for other packages
(`doc/mf6io/utl_spc.tex`). So a reference to an entry is really `(package,
period, position)`, and only a feature's is `(package, number)`. Inserting,
deleting or reordering a period's rows silently retargets the MVR and SPC
rows that refer to them. So does changing a grid package's active cells.

A grid array is a list in a different encoding, with DNODATA as "no entry".
Going from list to grid can fail, because grid entries have no boundname
and allow at most one entry per cell, and it renumbers the entries.

A **boundname isn't a key**. It can repeat on purpose, to "sum recharge
rates for entries with the same boundname" (`doc/mf6io/gwf/rch.tex`), so it's
a group label. OBS addresses simple packages by selection, not position: its
`id` is a boundname or a cell, and each period MF6 finds every entry that
matches. Flow observations report their sum (`bnd_rp_obs` in
`BoundaryPackage.f90`).

Roles attach to what can be addressed, so RCH and WELG can play `bound`, and
RCHA doesn't. SPCA reaches RCHA by alignment instead: it supplies whole
arrays of the same shape. Both SPC and SPCA are keyed by their target's key.
They differ only in what kind of key that is:

| Referrer | Target | Shared key |
|---|---|---|
| SPC `bndno` | entries (RCH, WEL, WELG, ...) and features (SFR, LAK, ...) | the target's bound number (`<=maxbound` within the period, `ifno`, `<=nlakeconn`, ...) |
| SPCA arrays | RCHA, EVTA | alignment on the grid's `ncpl` |

## Hypotheses

Five hypotheses, each testable and each cheap to abandon. The short labels
(H1–H5) are used in the other docs.

### H1: the logical level needs no sum types beyond enums and the grid

Every variant we've found is chosen by a tag. Where the tag sits:

| Level | Tag | Chooses | Level of the choice |
|---|---|---|---|
| file options | `READASARRAYS`, `READARRAYGRID` | input form (RCH vs. RCHA, CHD vs. CHDG) | layout |
| field | `CONSTANT`/`INTERNAL`/`OPEN/CLOSE`/`NETCDF`, `LAYERED` | array encoding, or where the values are | layout |
| row | union keyword (`STATUS`, `RATE`, `DIVERSION`, ...) | which attribute a row sets | layout (H2) |
| model | discretization type (DIS/DISV/DISU) | the grid's domain | **logical** |

`NETCDF` belongs with the array control records. It answers "where are
this array's values?", not "which parts of the schema exist?".

An input form is never selected at the binding row. CHDG and RCHA use the
ftypes `CHD6` and `RCH6`, and only an option in the file tells them apart,
so the loader has to read the file's options to pick the class.

What's left at the logical level is enums (`status`, connection type, ...),
which are plain column domains, and the grid type, which changes the domain
every array is indexed by. The grid is better treated as a parameter of
the model than as a variant (see "Grid as parameter" below).

If H1 holds, the candidate languages for a logical layer get simpler: SQL
DDL, Frictionless and a relational subset of our own TOML all become
viable, though none has sum types.

**What "functionally equivalent" means.** #287 calls RCH and RCHA
functionally equivalent. They give the same source term per cell per
period, so the hydrologic effect is the same. They aren't addressed the
same way: boundnames and list-based SPC need entries, and RCHA has
none. Each layout is a lens onto one logical
relation, and conversion goes through the relation where both lenses are
defined. flopy4 can implement that once, not once per variant pair, and
its error messages fall out of the partiality conditions.

**Evidence:** supported so far. The option classification found almost no
option that is both layout and logical, and the constraint audit found no
logical constraint triggered by a layout option. The DDL slice tests it
directly.

### H2: union records are sparse tables, and period blocks encode step functions

**H2a: union records are sparse tables written as deltas.** SFR's period
block is a log of updates to reach attributes. `1 STATUS
INACTIVE` and `1 RATE 0.1` set two columns of one logical row,
`(reach, period) → status, rate, stage, ...`. The keyword names the column.
That's entity-attribute-value (EAV) encoding of a sparse wide table. Arms
with their own key (`DIVERSION idv divflow`) set columns of a child table
keyed by `(reach, idv)`.

So union records aren't a logical sum type, and "databases don't have sum
types" stops being a gap. This needs checking per case. OC's
`SAVE HEAD ALL` / `PRINT BUDGET STEPS 1 3` reads more like
`(action, rtype) → step selection`, which still fits a table. MAW
`connstatus` and the LAK/UZF period settings look like SFR. A
counterexample would be an arm whose fields don't belong to one table.

**H2b: each period regime is a different encoding of a step function.** MF6
carries a period's data forward until the next block, but what a new block
means depends on the input form
([the four regimes](../xarray/representation.md#how-periods-persist)). List
blocks are snapshots: a step function written at its change points, where an
omitted row is removed, which a delta can't say. Advanced blocks are true
deltas. Layer and grid arrays are per-array snapshots. So one convention
doesn't cover them all, and a logical relation has to be stated per regime.

**Evidence:** untested. The DDL slice tests it.

### H3: a component is parameterized by its binding

A rule like `exchange_models` is "dynamic scope": the answer depends on
where the file is bound. A better way to see it: **a file is a
parameterized component, and the row that binds it supplies the
arguments.** Once the parameter is declared, a reference to it is ordinary
lexical scope again.

| Component | Parameter | Supplied by | Today |
|---|---|---|---|
| `utl-spc` / `utl-spca` | `target`: a package playing `bound` | SSM `FILEINPUT` row (`pname`) | rule `ssm_package` |
| `gwf-mvr` | `models`: one or two models | model name file (this model) or exchange (`exgmnamea`, `exgmnameb`) | rule `exchange_models` |
| `gwf-gnc` | `models`, as for MVR | model or exchange | CellID `model = "1"/"2"` |
| exchange cellids | `models` | the exchange's own name columns | CellID `model = "1"/"2"` |
| `utl-obs` | `target`: its parent package | the package's `OBS6 FILEIN` | nothing |
| `utl-ts` / `utl-tas` | `target`: its parent package | the package's `TS6` / `TAS6` | nothing |
| every package | `grid`: its model's discretization | the model | implicit in the cellid encoding |

Every child file is in this table. That clears the bar devtools #405 set
for new spec syntax: a construct used by enough fields that a second
consumer could implement it from the spec alone. Rules failed that test one
at a time. As parameters, together, they pass it.

It also matches a relational reading: a rule is a parent key column the
file format leaves out, and the parameter is that column.

**OBS is the hardest case,** and a good test: it needs all three kinds of
polymorphism at once.

- Parameter: an OBS file belongs to the package that binds it.
- Interface: the valid `obstype`s depend on the target's type
  (`[observations]` arms, declared per package).
- Sum type: `id` is `cellid | index | boundname`. Which arm applies depends
  on `obstype` in the same row, and the `boundname` arm on the *target's*
  `BOUNDNAMES` option.

**What stays a rule.** `flow_model` (SSM `pname`) isn't supplied by any
binding row of SSM. It comes from a GWF-GWT exchange naming the model, or
from FMI's `GWFBUDGET` file when there's no flow model in the simulation.
That's a genuine view, with its own sum type (exchange or file), and stays
a named rule. `mover_enabled` becomes `when` on the key set (#407). So the
rule registry would shrink from four entries to one.

**`when` and binding parameters are one construct.** The constraint audit
found that conditional presence (`when`) and component co-occurrence
("MVR needs MVT") have the same form: a predicate over context implies an
element is present or absent. What differs is where the predicate's names
live. Resolve them in a scope chain:

1. the component's own options and dimensions;
2. the model's other components;
3. the binding's parameters.

MVR's `MODELNAMES` shows it most clearly. The option exists only so the
file can state its binding arguments, and MF6 rejects it whenever they
disagree with the binding (`gwf-mvr.f90:785-798`). With a `models`
parameter, the option goes away.

**Evidence:** initially supported by the constraint audit, then **refuted as a per-file DFN
mechanism** after prototyping [parameter-sketch.md](parameter-sketch.md), `modflow-devtools#417`
(`binding-params`), and [flow-model-param.md](flow-model-param.md). Modeling a small, fixed-depth
simulation graph via Knuth attribute-grammar parameters on per-file DFNs added substantial
machinery (`params`, `File.args`, 5-field `ForeignKey`, copy rules) for only 5 binding sites
while leaving `flow_model`, `no_advanced_transport`, `mover_enabled`, and `utl-obs` outside the
mechanism. The underlying relational reading ("a parent key column serialized on a parent file's
binding row") still holds—and is captured cleanly by separating the **logical schema** (graph
entities and arrows) and **relational rules** (Datalog) from **parent-hosted fields (`hosts`)**
in the file layout IDL. See [layered-spec-plan.md](layered-spec-plan.md).

### H4: SPC/SPCA pairing is a key-kind match

If a role states what *kind* of key it uses (a bound number, or alignment
on `ncpl`), then "SPCA binds only to layer array packages" is a key-kind
mismatch, caught by the ordinary foreign key check. No `variant_of` declaration is
needed for validation. One could still help docs group the alternatives.

In programming-language terms, a role is a trait, and its key is an
associated type. Each `[keys]` entry is a trait impl. That also says roles
need one home: a central `[roles.*]` declaration (key kind, who may refer
to it, prose), with per-component `[keys]` as the impls. Declaring impls on
the target side keeps the set open, as MF6 itself does.

The same concept appears in devtools' proposed `Dim.kind` (`grid` vs.
`count`), the memory-level version of key kinds. One definition should
serve both.

**Evidence:** supported. The constraint audit confirmed that MF6 enforces the
SPC↔SPCA pairing in Fortran (`TspSpc.f90:360-380`), and the DFN only
implies it by naming. MF6 requires array-based SPC only for RCHA and EVTA.
Grid array-based packages have bound numbers, so they pair with list-based
SPC, as other packages do.

### H5: dynamic derivations are generated columns

From the derivation axis above: the logical level needs derived attributes
(generated columns) as well as base tables. A dynamic derivation like
`AUXMULTNAME` is a logical generated column. A static one can be
materialised by the lens.

**Evidence:** untested. The DDL slice models one boundary package with
`AUXMULTNAME` to check.

## Grid as parameter: re-encoding vs. regridding

Treating the grid as a model parameter sorts #287's mesh example into two
operations:

- **Re-encoding** keeps the domain and changes how cells are named: DIS
  cellid `(k, i, j)` ↔ node number, or a DIS model's NetCDF written as
  structured vs. UGRID layered mesh. That's a bijection, it's lossless, and
  it's layout. flopy4 can do it in general.
- **Regridding** changes the domain (DIS → an arbitrary DISV). That's
  interpolation, not schema, and it's out of scope for the spec.

#287's "converting a structured model to a UGRID mesh representation" is
mostly the first kind, so it's cheap.

## Design consequences

Where the hypotheses lead, for the spec and flopy4. [factoring.md](factoring.md) has the rule for
placing a constraint and when the spec should stop growing:

| Question | Answer |
|---|---|
| Are component variants (RCH/RCHA) sum types in flopy4? | No. Keep separate classes (users write `Rcha`), discriminate at load by ftype and `READASARRAYS` or `READARRAYGRID`, and convert between them through the logical relation. Discriminated unions are for typed slots and the loader. |
| Does the spec need `variant_of` to check SPCA → RCHA? | No. Key kinds on roles check it (H4). `variant_of` is optional, for docs. |
| Do `when`, MOVER, `READASARRAYS` and `NETCDF` share one construct? | `when` and MOVER do (H3). `READASARRAYS` and `NETCDF` are layout tags, in the same family as `CONSTANT`/`INTERNAL`. |
| What's the relational form of union records? | Sparse columns, written as EAV (H2). |
| Is the grid a per-component variant or a model parameter? | A model parameter. Conversions are re-encodings (layout) or regridding (out of scope). |
| Is `when` logical or layout? | It depends on the option it tests. `when` on a logical option means a column that only sometimes exists. On a layout option, it means a column that always exists but is only sometimes written. |
| How should flopy4 hold layout choices? | As given. Logical forms are views. See [layout-logical-decisions.md](layout-logical-decisions.md). |

## Plan

In order. Steps 1–4 are complete and established the evidence for separating the logical schema,
relational rules, and encoding IDLs. Following the evaluation of `modflow-devtools#417`, the
remaining work (Steps 5–7 and the DFN v2.0 restructuring) is organized into Phases 0–6 of
[layered-spec-plan.md](layered-spec-plan.md).

| # | Step | Status | Where |
|---|---|---|---|
| 1 | **Option classification.** Label every DFN option, with a failure threshold fixed beforehand. | Done ([option-classification.md](option-classification.md)) | desk |
| 2 | **Constraint audit.** Classify the constraints a valid simulation must satisfy by kind, level, DFN coverage and the database construct each would need. | Done ([constraint-audit.md](constraint-audit.md)) | desk |
| 3 | **DDL slice.** Hand-write SQL DDL for a slice of components covering every hard case, and run on real models. | Done ([ddl-export.md](ddl-export.md)) | devtools |
| 4 | **Parameter syntax sketch.** Write `[params]` for SPC, MVR, GNC, OBS and TS, and prototype in devtools #417. | Done; superseded by [layered-spec-plan.md](layered-spec-plan.md) | devtools |
| 5 | **Layered spec + binding-graph navigation.** Implement `logical/`, `rules/`, and `hosts`-based encoding IDLs, then wire `flopy4` navigation and validation (`OBS` included). | Active: Phases 0–5 of [layered-spec-plan.md](layered-spec-plan.md) and [binding-navigation.md](binding-navigation.md) | devtools + flopy4 |
| 6 | **One conversion end to end.** RCHA ↔ RCH (and WEL ↔ WELG) through an explicit logical intermediate. | Active: Phase 5 of [layered-spec-plan.md](layered-spec-plan.md) and [binding-navigation.md](binding-navigation.md) | flopy4 |
| 7 | **Post** a summary to #287 and publish `modflow-devtools` 2.0. | Planned: Phase 6 of [layered-spec-plan.md](layered-spec-plan.md) | GitHub |

### Step 3: the DDL slice

The slice: binding lists, WEL, RCH/RCHA, SFR, LAK and MVR, SSM and SPC,
GNC, exchanges, and OBS for one package. It tests whether every construct
translates to tables and keys, whether the rules are short enough as views
to put in the spec, and which language fits. It tests the hypotheses
directly:

- H1: no logical sum types except enums and the grid;
- H2: union records are sparse tables plus deltas, and each period regime
  has its own logical relation;
- H3: every rule except `flow_model` is a parent key column;
- H4: SPC/SPCA pairing is a key-kind match;
- H5: model one boundary package with `AUXMULTNAME` as a generated column.

From the earlier steps, also:

- put **dimensions in as first-class values**. Most shape constraints are
  `count(rows) = dim` or `≤ dim`, so `MAXBOUND` is a CHECK bound on a
  table's row count. A bound's key comes from the row, not from the
  dimension.
- key **a list entry by `(package, period, position)`** and a feature by
  `(package, number)`. A boundname is a non-unique indexed column.
- include **the grid as a relation** (cell → top, bot, area, idomain),
  supplied as a parameter. Most structural constraints (`TOP > BOT`, lake
  bed above cell bottom, UZF area ≤ cell area) are joins against it.
- put **option coherence** ("these options exclude each other") in a CHECK
  on the options row: a component's options are a one-row table.
- carry the four lens kinds and the three `RELEASETIMES` encodings (block,
  options record, file).
- expect a few misfits that need functions or recursive queries: monotone
  row order, SFR acyclicity, point-in-cell geometry. Keep them as named
  checks.

**How it's run.** SQLite 3 with `STRICT` tables and foreign keys on. A rule
is a declared constraint where one fits. Otherwise it's a view returning the
rows that break it. No rule counts as expressed until a test shows it
rejecting bad data and accepting good data. Anything specific to SQLite gets
flagged, so a result isn't only true of one dialect.

**Failure criteria, fixed before writing the DDL:**

| Test | Fails if |
|---|---|
| H1 | Two or more distinct constructs need a column whose type depends on another value and isn't an enum or the grid. Exactly one means it holds with a named exception. Constructs are counted, not fields. |
| H2a | Any SFR or LAK period arm doesn't set columns of the parent table or of one child table keyed by the arm's own key. One counterexample is enough. |
| H2b | A period regime's effective state can't be written as one view over its stored rows. |
| H3 | A rule other than `flow_model` needs anything beyond a column on the binding row, or a join through its binding chain. |
| H4 | Telling SPC targets from SPCA targets needs a discriminator other than the key kind, such as a variant declaration. |
| H5 | `AUXMULTNAME` can't be written as a generated column in a schema that fits every aux configuration. A view or a per-configuration schema counts as a failure of the stated form, with the alternative recorded. |
| Rule length | Fewer than 80% of rules take 10 or fewer lines, or a rule outside the named misfits takes more than 30. Comments and blank lines don't count. |
| SQL as the spec language | Fewer than half the slice's rules are declared constraints, not views. Then SQL stays useful as a checking notation, but isn't a candidate for the spec. |

**Predictions, written before looking:**

- H1 holds with one exception: time series names, where a value is
  `number | TS name`. Polymorphic references (MVR `id1`, SPC `bndno`) won't
  be another, since they're a pair of target and key, but they can't be
  plain foreign keys. They'll need one shared address table or a view.
- H2a holds for SFR and LAK.
- H2b holds. List snapshots and advanced deltas each take one view, the
  deltas with a window function or a correlated subquery.
- H3 holds. `exchange_models` is the most likely to be awkward, since the
  parameter has to be supplied by either a model or an exchange.
- H4 holds, as long as a key kind is stored per role and per package.
- H5 fails as stated. Aux names are values, so a generic schema has to store
  them in a child table, and a generated column can't read another table. It
  takes a view, or a schema generated per configuration.
- Rule length passes. SQL as the spec language is close, since the audit
  labels about 40% of its logical rules as assertions or as `CHECK(count…)`,
  and none of those can be declared in SQLite.

**First pass,** in `research/ddl-slice/` on devtools' `ddl-slice` branch (not
yet merged anywhere; its README has the details and what's left). H2a and H4
hold, and H2b holds for the three regimes in the slice. H5 fails as predicted.
H1 and H3 fail as worded, which wasn't predicted: H1 has four encoded sum types,
all expressible as exclusive columns, and `ssm_package`'s exemption for advanced
transport packages isn't on the binding chain. Rule length passes. SQL passes its
threshold at 62% declared.

**On real simulations,** in [ddl-export.md](ddl-export.md): the rules ran on the 260 corpus
models that load, and 49 built from MF6's autotests. No rule rejects a valid model, and no
verdict above changed: stage 3 added no fifth encoded sum type to H1, H2b holds on real data
for its three regimes, and `flow_model` stays the one rule H3 expected, with `ssm_package`'s
exemption. MF6 and the rules agree on 128 of 131 changed or baseline copies. Getting there
corrected several rules, and found two more array overruns in MF6.

A flopy4 counterpart exports a simulation to SQLite, and compares the checks with `keys.py`.
`keys.py` claims less, with no check of OBS ids, and it never fires where a rule doesn't.

[ddl-next-steps.md](ddl-next-steps.md) has what follows from this. Its working conclusion is that
the relational model is right but SQL is too verbose to be the spec, and it adds two steps before
the ones below: a frozen run on unseen models, and generating DDL from the DFNs.

### Step 4: parameter syntax sketch

*Completed and superseded by [layered-spec-plan.md](layered-spec-plan.md).* Done in
[parameter-sketch.md](parameter-sketch.md) and prototyped on `modflow-devtools#417`
(`binding-params`), with the attribute-grammar analysis in
[bindings-as-attribute-grammar.md](bindings-as-attribute-grammar.md) and the `flow_model`
follow-up in [flow-model-param.md](flow-model-param.md).

That prototype showed that threading graph relationships through per-file DFN parameters adds
high conceptual overhead for 5 binding sites while leaving `flow_model`, `no_advanced_transport`,
`mover_enabled`, and `utl-obs` outside the mechanism. Rather than merging #417, the plan pivots
to separating the **logical schema** (`logical/`), **relational rules** (`rules/constraints.dl`),
and **lean encoding IDLs** (`formats/mf6_files/` with `hosts`, plus `formats/mf6_memory/` and
`formats/mf6_netcdf/`). See [layered-spec-plan.md](layered-spec-plan.md) for the rationale and
Phases 0–6.

### Step 5: binding-graph navigation

Now Phase 5 of [layered-spec-plan.md](layered-spec-plan.md) (detailed in
[binding-navigation.md](binding-navigation.md)): generate `hosts`-backed attributes uniformly on
`Exchange`, `Solution`, `Package`, and `Spc`/`Spca`, simplify `LoadContext` to read
`Exchange.(model1, model2)` directly, and evaluate Layer 2 relational rules for cross-component
keys and the 22 previously missed `OBS` checks. #226 and #259 share the same attach operation;
see [layout-logical-decisions.md](layout-logical-decisions.md).

### Step 6: one conversion

RCHA ↔ RCH through an explicit intermediate (per-cell rate per period),
reporting partiality with the conditions from "Lenses" above. If that's
clean, EVT ↔ EVTA and CHD ↔ CHDG follow. If not, we learn where "one
logical relation" breaks. The partial-lens constraints the constraint audit
found (`READASARRAYS` excludes `SURF_RATE_SPECIFIED`, no TAS on DISU, and
so on) are exactly what the conversion should report.

CHD ↔ CHDG is a different kind of conversion from RCH ↔ RCHA, because both
sides have entries. Going to CHDG loses the boundname, requires at most one
entry per cell, and renumbers entries into node order, so MVR and SPC rows
that refer to them must be renumbered too or the conversion refused. It may
be the easier first conversion.

## What would change our minds

- An option that's irreducibly both layout and logical, used widely
  (step 1: not found).
- Many logical constraints triggered by layout options (step 2: not
  found).
- A union record whose arms don't fit one table (step 3).
- A child file whose context isn't supplied by its binding row, beyond
  `flow_model` (step 4). Each one is another rule, and if there are enough,
  the parameter construct isn't paying for itself.
- Conversion needing per-pair special cases beyond the stated conditions
  (step 6).

## To check against MF6

- What SSM `pname` refers to when FMI reads flow from a `GWFBUDGET` file.
- Whether OBS `id`'s `boundname` arm depends only on the target's
  `BOUNDNAMES`.
