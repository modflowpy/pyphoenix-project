# Concepts and terminology

FloPy 4 draws its vocabulary from MODFLOW 6 (`mf6io`), xarray, and scientific
Python. This page defines the core terms you will encounter when building,
loading, and inspecting models, and shows how they map to MODFLOW 6 and FloPy 3.

For contributor-facing architecture and design vocabulary, see the
[Developer glossary](dev/glossary.md).

## Simulation structure

| Term | Meaning | MODFLOW 6 | FloPy 3 | FloPy 4 |
| --- | --- | --- | --- | --- |
| **simulation** | Top-level unit of work containing one or more models, timing, solvers, and exchanges | simulation, `mfsim.nam` | `MFSimulation` | `Simulation` |
| **model** | One simulated process on a single grid, such as groundwater flow | model | `ModflowGwf` | `Gwf` |
| **package** | A component representing one input file within a model or simulation, such as a discretization or stress package | package | `ModflowGwfwel` | `Wel` |
| **utility** | A package that provides a supporting capability rather than a hydrologic process, such as observations or time-varying conductivity | utility | `ModflowUtlobs` | `Obs` |
| **exchange** | A connection coupling two models | exchange | `ModflowGwfgwf` | `Gwfgwf` |
| **solution** | The numerical solver applied to a set of models | solution (`IMS`, `EMS`) | `ModflowIms` | `Ims` |

MODFLOW 6 divides stress packages into two groups:

- **Simple stress packages** (`CHD`, `WEL`, `DRN`, `RIV`, `GHB`, `RCH`, `EVT`)
  can redefine their boundaries from one stress period to the next.
- **Advanced packages** (`MAW`, `SFR`, `LAK`, `UZF`) declare their features once
  in `PACKAGEDATA` and update feature settings in subsequent stress periods.

## Time

| Term | Meaning | MODFLOW 6 | FloPy 3 |
| --- | --- | --- | --- |
| **stress period** | A time interval over which boundary conditions and stresses remain constant | stress period | stress period |
| **time step** | A subdivision of a stress period that MODFLOW 6 solves for | time step | time step, `kstp` |
| **`kper`** | Zero-based stress period index in Python | `iper` in input files | `kper` (0-based) |
| **`iper`** | One-based stress period number in MODFLOW 6 input files | `iper` (1-based) | — |

In Python, `stress_period_data={0: ...}` corresponds to `BEGIN PERIOD 1` in the
written MODFLOW 6 input file. Note that MODFLOW 6's Fortran source code also
uses the variable name `kper`, which is 1-based.

## Stress package input forms

MODFLOW 6 supports three stress package input forms, in addition to the
keyword-led period blocks used by advanced packages. FloPy 4 provides a distinct
class for each form because their constructor arguments differ (for example,
`Rch` vs. `Rcha`), even though both share the `RCH6` file type in MODFLOW 6.

| Input form | MODFLOW 6 option | FloPy 4 examples | FloPy 3 |
| --- | --- | --- | --- |
| **list-based** | none | `Wel`, `Chd`, `Rch` | `ModflowGwfwel`, `stress_period_data` |
| **layer-array** | `READASARRAYS` | `Rcha`, `Evta` | `ModflowGwfrcha` |
| **grid-array** | `READARRAYGRID` | `Welg`, `Chdg` | `ModflowGwfchdg` |

Across every input form, omitting a `PERIOD` block for a stress period reuses
the data from the previous period. When a `PERIOD` block *is* present, however,
each form interprets missing items and empty blocks differently:

| Input form | New `PERIOD` block | Omitted item or array | Empty `PERIOD` block |
| --- | --- | --- | --- |
| **list-based** (and `MVR`) | Replaces all entries | Removed | Clears all entries |
| **layer-array** | Replaces the named arrays | Retains previous values | Retains previous values (pass an explicit zero array to turn off) |
| **grid-array** | Replaces the named arrays | Retains previous values by position | Clears all entries |
| **advanced** | Updates only the named features and settings | Retains previous settings | Changes nothing (deactivate features explicitly via settings) |

## Features, entries, and boundnames

| Term | Meaning | Addressed by | Stable across stress periods? |
| --- | --- | --- | --- |
| **feature** | An object declared once in an advanced package (an SFR reach, lake, multi-aquifer well, or UZF cell) | Feature number (`ifno`) from `PACKAGEDATA` | Yes |
| **list entry** | A single row in a list-based `PERIOD` block | Row position within that period's block | No |
| **grid entry** | An active boundary cell in a grid-array `PERIOD` block | Position among cells with a value in that period, in node order | No |
| **boundname** | Optional string label on a boundary row, enabled by `BOUNDNAMES` | Not a unique address | See below |

Because list and grid entry numbers are positional within each stress period,
entry 2 can refer to one well in period 1 and a different well in period 2.
Water mover (`MVR`) and stress package component (`SPC`) records that reference
entries by number must match that period's ordering. If you insert, delete, or
reorder rows in a period block, update any references that address those entries
by position.

A **boundname** is a label, not a unique identifier. Multiple entries can share
the same boundname, and a flow observation targeting that boundname reports the
sum of flows across all matching entries.

Layer-array packages (`READASARRAYS`) do not have positional entries; they
specify one value per vertical column of the grid (`ncpl`), and no other package
references them by entry number.

## Control records and external files

MODFLOW 6 arrays and lists can be stored inside a package file or in separate
files referenced by a **control record**:

- **`CONSTANT`**: Stores a single uniform value inline.
- **`INTERNAL`**: Stores array or list values inline inside the package file.
- **`OPEN/CLOSE`**: Points to an **external file** (either text/ASCII or binary
  with `(BINARY)`).

When loading models lazily or writing large models with
`WriteContext`, FloPy 4 distinguishes between **internal** (inline) data,
**external** text files, and **binary** external files. See
[Large models](examples/large-models.ipynb) for details.

## Grids, coordinates, and files

| Term | Meaning | Notes |
| --- | --- | --- |
| **name file** | File listing the components of a simulation (`mfsim.nam`) or model | Two words, matching `mf6io`. |
| **`cellid`** | Cell address: `(layer, row, col)` on DIS, `(layer, cell)` on DISV, or `node` on DISU | 0-based in Python; written 1-based in MODFLOW 6 input files. |
| **user node**, **reduced node** | Cell index counting all grid cells vs. counting only active cells retained after applying `IDOMAIN` | Input files use user nodes. |
| **`x`, `y` vs. `x_world`, `y_world`** | Local grid coordinates (`x`, `y`) vs. world coordinates (`x_world`, `y_world`) after applying `XORIGIN`, `YORIGIN`, and `ANGROT` | FloPy 3 refers to local coordinates as "model coordinates". |
| **`to_xarray()`** | Exports a component to xarray (`Dataset` or `DataTree`) with grid coordinates attached | Period arrays use `<name>_kper` dimensions for the stress periods present. |

## Common MODFLOW 6 acronyms

| Acronym | Meaning |
| --- | --- |
| **MF6** | MODFLOW 6 |
| **DIS, DISV, DISU** | Structured, vertex, and unstructured discretizations |
| **TDIS** | Time discretization |
| **IMS, EMS** | Iterative and explicit model solutions |
| **GRB** | Binary grid file |
| **HDS** | Binary head file |
| **CBC** | Cell-by-cell budget file |
| **ATS** | Adaptive time step utility |
| **TS, TAS** | Time series and time-array series |
| **TVK, TVS** | Time-varying hydraulic conductivity and time-varying storage |
| **OBS** | Observations utility |
| **NCF** | Model NetCDF utility |
| **HPC** | High-performance computing utility |
| **MVR** | Water mover package |
| **GNC** | Ghost-node correction package |
| **SSM** | Source and sink mixing package |
| **SPC, SPCA** | Stress package component (list-based and array-based) |
| **CF, UGRID** | Climate and Forecast metadata conventions and unstructured grid conventions for NetCDF |
