# Where a fact belongs: DFN, classes, codec, checks

Written 2026-11-05, from a review of #544. This is the design rule for deciding where a
constraint or a piece of format knowledge goes. The aim is the least conceptual machinery and
code that still does the job. The terms (layout, logical, lens, binding) are the ones in
[overview.md](overview.md), and the constraint kinds (K1-K10, L) are from
[constraint-audit.md](constraint-audit.md).

## The factoring

> **Update (2026-12-28):** [layered-spec-plan.md](layered-spec-plan.md) splits the monolithic DFN
> into three orthogonal layers in `modflow-devtools`: **logical schema** (`logical/`),
> **relational rules** (`rules/constraints.dl`), and **lean encoding IDLs**
> (`formats/mf6_files/`, `formats/mf6_memory/`, `formats/mf6_netcdf/`). The three principles and
> three structural changes below still apply directly.

```
logical/ + formats/mf6_files/ ──compile once──► classes ──► one read/write pair per field kind ──► text
                                                   │
rules/constraints.dl ─────────compile/eval─────────┴──► relational checks over loaded components
                                                        (+ named Python checks for geometry/runtime misfits)
```

Each part answers one question:

| Part | Its question |
|---|---|
| **Logical schema (`logical/`)** | What is a simulation? Entities, graph arrows, roles, option labels, period semantics, and variant lenses. |
| **File layout IDL (`formats/mf6_files/`)** | How does MF6 serialize input files, for any client (`mf6ivar`, IDM, `flopy4`)? Blocks, fields, local keys, `hosts`, parse-time inputs. |
| **Relational rules (`rules/constraints.dl`)** | Which cross-component invariants must hold? Declarative Datalog subset, compilable to SQLite views or Python checks. |
| **Classes** | What can exist in Python? Their types and field metadata are the only runtime schema `flopy4` reads. |
| **Codec** (`converter`, `codec`) | How is each kind of field written down? One read/write pair per kind, written once. |
| **Named checks** | Checks that don't fit relational logic (point-in-cell geometry, runtime-state checks, custom diagnostics). Plain named functions. |

Three principles follow:

1. **Compile once.** The DFN is the source and the classes are its compiled form. If the runtime
   has to read the source again, or rerun part of the compiler, the compiled form is incomplete,
   and the fix is in codegen. We rejected the alternative of building classes from DFNs at import:
   readable generated source, type checking and IDE support matter to users.
2. **Variation is data, mechanism is code.** A fact that varies by component or field goes in the
   schema. Something uniform, or special to one or two components, is code, written once.
3. **Make it unrepresentable before validating it.** A rule the types make impossible needs no
   metadata, no validator and no error message.

## Where a constraint goes

Ask these in order, and stop at the first yes:

1. **Can the object model's structure make it impossible?** Then do that.
2. **Is it about how text encodes something?** Then it goes in the codec.
3. **Is it a declarative fact about one field or one table, true for any client?** Then it goes in
   the DFN, enforced by one generic validator per key rather than one per field.
4. **Otherwise** it's a named check, in code.

| Kind | n in audit sample | Home | Examples |
|---|---|---|---|
| K1 lexical / format | 10 | codec, with per-field facts (`index`) in the file layout IDL | control records, `LAYERED`, ordering conventions |
| L lens domain | 6 | lens partiality conditions in `logical/concepts/`, enforced by codec/converters | binary lists with text columns, TAS on DISU, RCH → RCHA conditions |
| K2 type and domain | 27 | structure for types and enums; file IDL for single-field ranges; relational rule or named check for row comparisons | `Literal` tokens, `> 0`, `[0, 1]`; `THTS > THTR` |
| K3 shape and dimension | 10 | structure where the count can be computed; otherwise file IDL `shape` | computed `maxbound`, array shapes |
| K4 conditional presence | 19 | file IDL `when`, for the component's own options and dimensions | `boundnames`, `surf_rate_specified` |
| K5 option coherence | 14 | relational rule (`rules/constraints.dl`), or named check | NPF's 7 rules, `UNIT_CONVERSION` |
| K6 keys and uniqueness | 12 | local `pk` in the file IDL; cross-list/cross-component uniqueness in `rules/constraints.dl` | `keys.py`, SSM `sources` vs. `fileinput` |
| K7 referential | 21 | structure where it is a `hosts`-backed object reference; local `fk` in file IDL; cross-component & role FKs in `rules/constraints.dl` | children, `Exchange.(model1, model2)`, `Spc.flow_package`, MVR/SPC/OBS checks |
| K8 co-occurrence and consistency | 19 | relational rule (`rules/constraints.dl`) | MVR ⇒ MVT, LKT ⇒ LAK, same grid across an exchange |
| K9 temporal | 7 | relational rule or named check | increasing periods, TS coverage |
| K10 structural / physical | 18 | relational rule (including recursive graph checks like SFR acyclicity) or named check (geometry) | `TOP > BOT`, SURFDEP ≤ thickness, acyclic SFR |

Sample counts show the sample only, not MF6 as a whole (see the audit's Limits).

## Stopping rule for the specification

**No general-purpose expression language in the file IDL or constraint layer.** A free-form
predicate inside a TOML string is an ad hoc second programming language that every consumer has
to implement. In [layered-spec-plan.md](layered-spec-plan.md), the per-file IDL stays free of
cross-component logic, and cross-component invariants live in a small, **non-Turing-complete**
Datalog subset (`rules/constraints.dl`) with guaranteed termination and direct compilation to
SQLite views or Python checks. Geometry and runtime-state checks stay as named Python functions.

**A new key has to earn its place.** It costs a change to the spec, the validator, codegen and the
runtime, against one function for a check. It should have many uses of one form, or a consumer
other than flopy4. Keys already in use with few uses deserve the same question when they next
change: `write_if_empty` (2), `allow_zero` (4), `dynamic` (7).

**Complete coverage is a non-goal for flopy4.** MF6 has 1,279 check sites and stays the authority;
per-file DFNs alone fully express only 20 of the 166 sampled rules. flopy4 has to reject what it
can't represent or round-trip. Beyond that, a check is a convenience, worth writing when failing
early saves a user real time.

### How this meets earlier decisions

- **`[params]` and `File.args` are replaced by `hosts` + `logical/` + `rules/`** (decided
  2026-12-28; see [layered-spec-plan.md](layered-spec-plan.md)). Prototyping `binding-params`
  (devtools #417) and drafting [flow-model-param.md](flow-model-param.md) showed that per-file
  attribute-grammar parameters failed the parsimony bar: 5 binding sites required 2 copy rules, a
  5-field `ForeignKey` union, and still left `flow_model`, `no_advanced_transport`,
  `mover_enabled`, and `utl-obs` outside the mechanism. Splitting the graph (`logical/`) and
  constraints (`rules/constraints.dl`) from parent-hosted serialization (`hosts` in
  `formats/mf6_files/`) keeps the file IDL minimal while handling every cross-component case
  uniformly.
- **Per-file `when` stays strictly local** (own options and dimensions). `MODELNAMES` is marked a
  layout option driven by `owner is Exchange` rather than a parameter-testing `when`.
- **The DDL work feeds directly into `rules/constraints.dl`.** Instead of maintaining 1,900 lines
  of hand-written SQL or adding bespoke keys to per-file DFNs, `logical/` + `rules/constraints.dl`
  compile to SQLite DDL + views (and lightweight Python checks).
- **A file-IDL `when` and a derived option aren't in conflict.** The file IDL says what the file
  requires; the class can compute the option that satisfies it (see below).

## Three structural changes

These remove constraints rather than enforce them. Not started, and not part of #544.

### 1. Variant flags become class constants

`readasarrays` and `readarraygrid` are settable booleans defaulting to `True`, in 8 generated
files. The class already is the variant, so `Rcha(readasarrays=False)` looks like an illegal state.
This follows [overview.md](overview.md#design-consequences): separate classes, discriminated at
load.

- [ ] Codegen emits them as class constants, and the writer writes them from there
- [ ] `is_grid_package` reads the constant, not the field's presence
- [ ] Decide what happens to a flopy3 or user script passing the keyword
- [ ] Check `readasarrays=False` really is rejected or meaningless first: it hasn't been tried

### 2. Options derived from what they describe

As `maxbound` already is, computed from the rows:

- **`boundnames`** from whether any row has a name. It covers 40 of the DFNs' 62 `when` uses. It's a
  logical option in [option-classification.md](option-classification.md), so deriving it doesn't
  change meaning, but a file with `BOUNDNAMES` on and no names wouldn't round-trip byte for byte,
  against "hold layout choices as given". Nothing can refer to a name that doesn't exist, so this
  looks acceptable, but it needs deciding.
- **`MODELNAMES`** from the binding: on when the component is bound under an exchange. Its pure
  encoding label and the sketch's two-way `when` both support this. It waits for binding navigation.

Both change the API. Removing a constructor argument needs a `legacy_kwargs` entry or a deprecation.

- [ ] Decide `boundnames`, including the round trip above
- [ ] `MODELNAMES`, after [step 5](overview.md#step-5-binding-graph-navigation)
- [ ] Look for others of this form before deciding the mechanism. `auxiliary` is the obvious
  candidate, and harder, since `aux` columns are named by it

### 3. One encoding per fact

STO's `stress_period_data` has both `Literal["steady-state", "transient"]` and
`valid=("steady-state", "transient")`, and `valid` also drives `_to_valid`, the case-insensitive
spelling converter.

- [ ] Codegen emits the `Literal` only, and the converter reads the allowed tokens from the type
- [ ] Do the same wherever else `valid` and the annotation say the same thing (3 files use `valid=`)

## The test behind this

#544 as first written read block structure from stored DFNs and values from the classes, joined by
`attr_names`, which reran codegen's spec at load. To see whether the runtime needed the DFNs:

- **Comparison.** Class-only routing against the DFN's, across all 129 classes: 368 blocks and 1,223
  row keys. Block order and header kinds match everywhere. 1,219 keys matched, with stand-ins for
  the facts below; the other 4 were PRP's keyword tokens and TS's alias.
- **Spike.** The DFN reads replaced by class introspection, and `flopy4/mf6/dfns` deleted, on nine
  test files including the round-trip suite: 740 passed and 241 snapshots matched, the same as the
  unmodified branch. The same 4 tests failed in both, for lack of an `mf6` executable.

Limits: that was nine test files, not the smoke suite or the whole suite, and nothing went through
MF6. The spike had stand-ins for the missing facts.

**What the classes lacked** was one fact, already in the DFN and dropped by codegen: which component
fields are untagged (STO `stress_period_data`, TAS's array, list rows that lead with a value, like LAK's). It's
`tagged = false` in the DFN, or derived for a list. The spike hardcoded two more that turned out not to
need emitting: the `NAME` alias was already on the class (`_aliases`), and a computed `maxbound` always
comes first in `dimensions`, which a test now holds.

So the classes were an incomplete compile, not the DFN an insufficient spec, and no DFN changes were
needed. The result:
[converter-simplification.md](../io/converter-simplification.md#classes-as-the-one-runtime-schema).

## What would change our minds

- A runtime need that field metadata can't express without restating a DFN block in a vocabulary of
  its own (the objection that ended `BlockSpec`).
- A non-Python consumer asking for a rule in the DFN. That's what the "second consumer" test is for.
- A family of named checks with one repeated form, which would be the case for a key.
- [ddl-next-steps.md](ddl-next-steps.md)'s steps 5 and 7 overturning the verbosity judgement, which
  would change what a named rule is written in, not where the rule belongs.
