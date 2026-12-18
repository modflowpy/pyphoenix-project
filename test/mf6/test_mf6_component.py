"""Test basic MF6 component behaviors like initialization, modification, access."""

import copy
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from modflow_devtools.misc import set_dir

from flopy4.mf6.component import FNAMES
from flopy4.mf6.enums import NetCDFFormat
from flopy4.mf6.gwf import Chd, Dis, Disv, Gwf, Ic, Npf, Oc
from flopy4.mf6.ims import Ims
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.tdis import Tdis
from flopy4.mf6.utils.grid import StructuredGrid, VertexGrid
from flopy4.mf6.utils.time import Time
from flopy4.mf6.utl.ncf import Ncf
from flopy4.mf6.write_context import WriteContext
from flopy4.spec import reference_names


def test_registry():
    from flopy4.mf6.gwt.ic import Ic as GwtIc

    assert FNAMES["sim-nam"] is Simulation
    assert FNAMES["sim-tdis"] is Tdis
    assert FNAMES["gwf-nam"] is Gwf
    # Qualified keys are deterministic regardless of import order.
    assert FNAMES["gwf-npf"] is Npf
    assert FNAMES["gwf-ic"] is Ic
    assert FNAMES["gwt-ic"] is GwtIc
    assert FNAMES["gwf-oc"] is Oc


def test_ftype_ga_variants():
    """G/A-variant package classes (Chdg, Drng, Evta, Ghbg, Rcha, Rivg,
    Welg) share their base's namefile ftype -- confirmed against real MF6
    source (gwf.f90's package-type dispatch has no 'CHDG6'/'RCHA6'/etc.
    case at all, only 'CHD6'/'RCH6'/...; a real run rejects the unabridged
    token with "Model package type not supported"). Legacy flopy's
    dfn_file_name='gwf-chdg.dfn' describes the DFN/class identity, not the
    namefile-level ftype -- don't infer the latter from the former."""
    from flopy4.mf6.gwf.chd import Chd
    from flopy4.mf6.gwf.chdg import Chdg
    from flopy4.mf6.gwf.rch import Rch
    from flopy4.mf6.gwf.rcha import Rcha

    assert Chd.ftype == "CHD6"
    assert Chdg.ftype == "CHD6"
    assert Rch.ftype == "RCH6"
    assert Rcha.ftype == "RCH6"


def test_ftypes_registry():
    from flopy4.mf6.component import get_ftypes
    from flopy4.mf6.gwf.dis import Dis as GwfDis
    from flopy4.mf6.gwt.dis import Dis as GwtDis

    ftypes = get_ftypes()

    assert ftypes["gwf6"] is Gwf
    assert ftypes["gwf-dis6"] is GwfDis
    assert ftypes["gwt-dis6"] is GwtDis


def test_init_empty_sim():
    sim = Simulation()


def test_init_gwf_explicit_dims():
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    grid = StructuredGrid(nlay=1, nrow=2, ncol=2)
    dims = {
        "nper": time.nper,
        "nlay": grid.nlay,
        "nrow": grid.nrow,
        "ncol": grid.ncol,
        "nodes": grid.nnodes,
    }
    dis = Dis(dims=dims)
    ic = Ic(dims=dims)
    oc = Oc(dims=dims)
    npf = Npf(dims=dims)
    chd = Chd(dims=dims)
    gwf = Gwf(
        dis=dis,
        ic=ic,
        oc=oc,
        npf=npf,
        chd=[chd],
        dims=dims,
    )

    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    # k broadcast to array via dims
    assert np.array_equal(npf.k, np.ones(4))


@pytest.mark.skip(reason="TODO")
def test_init_gwf_from_grid_context():
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    grid = StructuredGrid(nlay=1, nrow=2, ncol=2)
    # TODO maybe a dumb idea, but we could put the
    # time and grid in a context manager? then you
    # don't have to pass them into each component.
    with Discretization(grid, time):
        dis = Dis()
        ic = Ic()
        oc = Oc()
        npf = Npf()
        chd = Chd()
        gwf = Gwf(
            dis=dis,
            ic=ic,
            oc=oc,
            npf=npf,
            chd=[chd],
        )

    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    assert np.array_equal(npf.k, np.ones(4))


def test_init_gwf_dis_first():
    dis = Dis()
    gwf = Gwf(dis=dis)
    ic = Ic(parent=gwf)
    oc = Oc(parent=gwf)
    npf = Npf(parent=gwf)
    chd = Chd(parent=gwf)

    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    # k is a scalar default here -- no parent dims given to broadcast against
    assert npf.k == 1.0


def test_init_gwf_disv_first():
    dis = Disv(nlay=1, ncpl=4)
    gwf = Gwf(dis=dis)
    ic = Ic(parent=gwf)
    oc = Oc(parent=gwf)
    npf = Npf(parent=gwf)
    chd = Chd(parent=gwf)

    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    # k is a scalar default here -- no parent dims given to broadcast against
    assert npf.k == 1.0


def test_init_gwf_dis_first_with_grid():
    grid = StructuredGrid(nlay=1, nrow=10, ncol=10)
    gwf = Gwf(dis=grid)
    dis = gwf.dis
    ic = Ic(parent=gwf)
    oc = Oc(parent=gwf)
    npf = Npf(parent=gwf)
    chd = Chd(parent=gwf)

    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    # k is a scalar default here -- no parent dims given to broadcast against
    assert npf.k == 1.0


@pytest.fixture
def usg():
    d = {
        "vertices": [
            [0, 0.0, 1.0],
            [1, 1.0, 1.0],
            [2, 2.0, 1.0],
            [3, 0.0, 0.0],
            [4, 1.0, 0.0],
            [5, 2.0, 0.0],
        ],
        "iverts": [[0, 1, 4, 3], [1, 2, 5, 4]],
        "xcenters": [0.5, 1.5],
        "ycenters": [0.5, 0.5],
    }
    return d


@pytest.fixture
def vgrid(usg):
    d = {}
    d["vertices"] = usg["vertices"]
    cell2d = []
    for n in range(len(usg["iverts"])):
        cell2d_n = [
            n,
            usg["xcenters"][n],
            usg["ycenters"][n],
        ] + usg["iverts"][n]
        cell2d.append(cell2d_n)
    d["cell2d"] = cell2d
    d["ncpl"] = len(cell2d)
    d["nlay"] = 3
    return d


def test_init_gwf_disv_first_with_grid(vgrid):
    grid = VertexGrid(
        nlay=vgrid["nlay"], ncpl=vgrid["ncpl"], vertices=vgrid["vertices"], cell2d=vgrid["cell2d"]
    )
    gwf = Gwf(dis=grid)
    dis = gwf.dis
    ic = Ic(parent=gwf)
    oc = Oc(parent=gwf)
    npf = Npf(parent=gwf)
    chd = Chd(parent=gwf)

    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    # k is a scalar default here -- no parent dims given to broadcast against
    assert npf.k == 1.0


# TODO: should dis packages support arbitrary default dimension values?
#       does this test serve a purpose if not- how should inconsistent
#       dimensions be managed?
@pytest.mark.skip(reason="TODO FIX")
def test_init_gwf_top_down_misaligned():
    grid = StructuredGrid(nlay=1, nrow=10, ncol=10)
    dims = {
        "nrow": grid.nrow,
        "ncol": grid.ncol,
    }
    gwf = Gwf()
    with pytest.raises(ValueError, match=r"group '/dis' is not aligned with its parents"):
        dis = Dis(parent=gwf, **dims)

    # passing dims explicitly to gwf doesn't work either.
    # one MUST create the component declaring dims first.
    with pytest.raises(ValueError, match=r"group '/dis' is not aligned with its parents"):
        Gwf(dims=dims)


def test_init_sim_explicit_dims():
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    grid = StructuredGrid(nlay=1, nrow=10, ncol=10)
    dims = {
        "nlay": grid.nlay,
        "nrow": grid.nrow,
        "ncol": grid.ncol,
    }
    dis = Dis(**dims)
    dims["nper"] = time.nper
    dims["nodes"] = grid.nnodes
    ic = Ic(dims=dims)
    oc = Oc(dims=dims)
    npf = Npf(dims=dims)
    chd = Chd(
        stress_period_data={0: [((0, 0, 0), 1.0), ((0, 9, 9), 0.0)]},
    )
    gwf = Gwf(
        dis=dis,
        ic=ic,
        oc=oc,
        npf=npf,
        chd=[chd],
        dims=dims,
    )
    tdis = Tdis(dims=dims)
    sim = Simulation(tdis=tdis, models=[gwf])

    assert sim.tdis is tdis
    assert sim["gwf-1"] is gwf
    assert sim._children["tdis"] is tdis
    assert sim._children["gwf-1"] is gwf
    assert gwf.dis is dis
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd
    # k is stored as a plain attrs field; use to_xarray() for Dataset access
    assert np.array_equal(sim["gwf-1"].npf.k, np.ones(100))
    assert np.array_equal(sim["gwf-1"].npf.to_xarray()["k"].values, np.ones((1, 10, 10)))


def test_sim_children_list():
    gwf = Gwf(name="flow")
    ims = Ims(name="solver")
    sim = Simulation(models=[gwf], solutiongroup=[ims])

    assert sim.models == [gwf]
    assert sim.solutiongroup == [ims]
    assert sim["flow"] is gwf
    assert sim["solver"] is ims
    assert gwf.parent is sim


def test_sim_children_single():
    gwf = Gwf(name="flow")
    ims = Ims()
    sim = Simulation(models=gwf, solutiongroup=ims)

    assert sim.models == [gwf]
    assert sim.solutiongroup == [ims]
    assert sim["flow"] is gwf


def test_sim_children_unnamed():
    from flopy4.mf6.gwt import Gwt

    sim = Simulation(models=[Gwf(), Gwt(), Gwf()], solutiongroup=[Ims()])

    assert [m.name for m in sim.models] == ["gwf-1", "gwt-1", "gwf-2"]
    assert sim.solutiongroup[0].name == "ims-1"


def test_sim_children_name_collision():
    with pytest.raises(ValueError, match="collides"):
        Simulation(models=[Gwf(name="flow"), Gwf(name="flow")])


def test_sim_children_bottom_up():
    sim = Simulation()
    gwf = Gwf(parent=sim, name="flow")
    unnamed = Gwf(parent=sim)

    assert sim.models == [gwf, unnamed]
    assert unnamed.name == "gwf-2"
    with pytest.raises(ValueError, match="collides"):
        Gwf(parent=sim, name="flow")


def test_sim_children_setitem_delitem():
    sim = Simulation(models=[Gwf(name="flow")])
    replacement = Gwf()
    sim["flow"] = replacement

    assert sim.models == [replacement]
    assert replacement.name == "flow"
    del sim["flow"]
    assert sim.models == []


def _wel(**kwargs):
    from flopy4.mf6.gwf import Wel

    return Wel(stress_period_data={0: [((0, 0, 0), -1.0)]}, **kwargs)


def test_child_names_by_class():
    from flopy4.mf6.gwf.chdg import Chdg

    gwf = Gwf(name="model", dis=Disv(), chd=[Chd(), Chdg()], wel=[_wel(), _wel()])

    assert gwf.dis.name == "disv"
    assert [c.name for c in gwf.chd] == ["chd-1", "chd-2"]
    assert [w.name for w in gwf.wel] == ["wel-1", "wel-2"]
    assert gwf["disv"] is gwf.dis


def test_child_names_given_kept():
    gwf = Gwf(wel=[_wel(), _wel(name="wel")])

    assert [w.name for w in gwf.wel] == ["wel-1", "wel"]
    with pytest.raises(ValueError, match="collides"):
        Gwf(wel=[_wel(name="north"), _wel(name="north")])


def test_child_names_given_avoided_by_automatic():
    gwf = Gwf(wel=[_wel(), _wel(name="wel-1")])

    assert [w.name for w in gwf.wel] == ["wel-2", "wel-1"]


def test_detached_name_is_none():
    assert _wel().name is None


def test_child_names_not_renumbered_on_delete():
    gwf = Gwf(wel=[_wel(), _wel()])
    second = gwf.wel[1]
    del gwf["wel-1"]

    assert list(gwf) == ["wel-2"]
    assert second.name == "wel-2"
    added = _wel(parent=gwf)
    assert added.name == "wel-3"
    assert second.name == "wel-2"


def test_child_rename_sticks():
    gwf = Gwf(name="model", wel=[_wel()])
    w = gwf.wel[0]
    w.name = "north"

    assert list(gwf) == ["north"]
    assert w.name == "north"
    assert w.filename == Path("model.north.wel")


def test_child_rename_clash_raises():
    gwf = Gwf(wel=[_wel(), _wel()])
    gwf.wel[1].name = "wel-1"

    with pytest.raises(ValueError, match="collides"):
        gwf._children


def test_child_names_plain_assignment():
    gwf = Gwf(name="model")
    gwf.wel = [_wel(), _wel()]

    assert [w.name for w in gwf.wel] == ["wel-1", "wel-2"]
    assert gwf.wel[0].filename == Path("model.wel-1.wel")


def test_child_names_list_mutation():
    gwf = Gwf(name="model", wel=[_wel()])
    gwf.wel.append(w := _wel())
    gwf.wel.insert(0, x := _wel())
    gwf.wel += [y := _wel()]

    assert (w.name, x.name, y.name) == ("wel-2", "wel-3", "wel-4")
    assert w.parent is gwf


def test_child_names_assignment_clash():
    gwf = Gwf(wel=[_wel()])
    old = gwf.wel

    with pytest.raises(ValueError, match="collides"):
        gwf.wel.append(_wel(name="wel-1"))
    with pytest.raises(ValueError, match="collides"):
        gwf.wel = [_wel(name="a"), _wel(name="a")]
    assert gwf.wel is old
    assert [w.name for w in gwf.wel] == ["wel-1"]


def test_child_list_copies():
    gwf = Gwf(wel=[_wel()])

    for copied in (copy.deepcopy(gwf), pickle.loads(pickle.dumps(gwf))):
        copied.wel.append(w := _wel())
        assert w.parent is copied
        assert w.name == "wel-2"
    assert len(gwf.wel) == 1


def test_setitem_names():
    gwf = Gwf()
    gwf["north"] = _wel()
    gwf["south"] = _wel(name="south")

    assert [w.name for w in gwf.wel] == ["north", "south"]
    with pytest.raises(ValueError, match="rename it first"):
        gwf["east"] = _wel(name="west")


def test_default_filenames():
    from flopy4.mf6.exg import Gwfgwf
    from flopy4.mf6.gwf.chdg import Chdg
    from flopy4.mf6.gwf.rcha import Rcha
    from flopy4.mf6.utl import Ts

    ts = Ts(
        time_series_name=Ts.TimeSeriesName(time_series_names=("a",)),
        interpolation_method=Ts.InterpolationMethod(interpolation_method=("linear",)),
        timeseries=[(0.0, (1.0,))],
    )
    gwf = Gwf(
        name="model",
        dis=Disv(),
        npf=Npf(),
        chd=[Chd(), Chdg()],
        rch=[Rcha()],
        wel=[_wel(ts=[ts])],
    )
    exg = Gwfgwf(exgmnamea="model", exgmnameb="model")
    sim = Simulation(name="sim", models=[gwf], solutiongroup=[Ims()], exchanges=[exg])
    list(sim)
    list(gwf)

    assert gwf.dis.filename == Path("model.disv")
    assert gwf.npf.filename == Path("model.npf")
    assert [c.filename for c in gwf.chd] == [Path("model.chd-1.chd"), Path("model.chd-2.chd")]
    assert gwf.rch[0].filename == Path("model.rch-1.rch")
    assert gwf.wel[0].filename == Path("model.wel-1.wel")
    list(gwf.wel[0])
    assert ts.filename == Path("model.wel-1.ts-1.ts")
    assert gwf.filename == Path("model.nam")
    assert sim.tdis.filename == Path("sim.tdis")
    assert sim.solutiongroup[0].filename == Path("sim.ims-1.ims")
    assert exg.filename == Path("sim.gwfgwf-1.gwfgwf")


def test_subpackage_filename_under_shortened_filename():
    # model.dis drops the name, but its NCF keeps it: model.dis.ncf, not
    # model.ncf, which could be a model-level package's file
    ncf = Ncf(ncpl=2, latitude=[35.0, 36.0], longitude=[-120.0, -121.0])
    dis = Dis(nlay=1, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.ncf = ncf
    gwf = Gwf(name="model", dis=dis)
    list(gwf)
    list(dis)

    assert dis.filename == Path("model.dis")
    assert ncf.filename == Path("model.dis.ncf")


def test_named_like_extension():
    gwf = Gwf(name="model", wel=[_wel(name="wel"), _wel()])
    list(gwf)

    assert [w.filename for w in gwf.wel] == [Path("model.wel"), Path("model.wel-2.wel")]


def test_default_filename_detached():
    w = _wel()

    assert w.filename == Path("wel.wel")
    assert Gwf().filename == Path("gwf.nam")


def test_filename_set_and_reset():
    gwf = Gwf(name="model", wel=[_wel(filename="north.wel")])
    w = gwf.wel[0]

    assert w.filename == Path("north.wel")
    w.name = "renamed"
    assert w.filename == Path("north.wel")  # a set filename doesn't follow
    w.filename = None
    assert w.filename == Path("model.renamed.wel")


def test_subpackage_filename_under_set_filename():
    from flopy4.mf6.utl import Ts

    ts = Ts(
        time_series_name=Ts.TimeSeriesName(time_series_names=("a",)),
        interpolation_method=Ts.InterpolationMethod(interpolation_method=("linear",)),
        timeseries=[(0.0, (1.0,))],
    )
    w = _wel(filename="north.wel", ts=[ts])
    list(w)

    assert ts.filename == Path("north.ts-1.ts")


def _wel_sim(workspace, wel):
    return Simulation(
        name="sim",
        workspace=workspace,
        tdis=Tdis(nper=1),
        models=[
            Gwf(
                name="model",
                dis=Dis(nlay=1, nrow=1, ncol=2, top=1.0, botm=[0.0]),
                npf=Npf(),
                ic=Ic(),
                wel=wel,
            )
        ],
        solutiongroup=[Ims()],
    )


def test_rename_after_write_uses_new_filename(function_tmpdir):
    sim = _wel_sim(function_tmpdir, [_wel(), _wel()])
    sim.write()
    assert (function_tmpdir / "model.wel-2.wel").exists()

    sim["model"].wel[1].name = "north"
    sim.write()

    assert (function_tmpdir / "model.north.wel").exists()
    nam = (function_tmpdir / "model.nam").read_text()
    assert "model.north.wel" in nam
    assert "model.wel-2.wel" not in nam


def test_loaded_package_keeps_filename_on_rename(function_tmpdir):
    _wel_sim(function_tmpdir, [_wel(filename="custom.wel")]).write()
    sim = Simulation.load(function_tmpdir / "mfsim.nam")
    (w,) = sim["model"].wel
    w.name = "north"

    assert w.filename == Path("custom.wel")


def test_filename_collision_raises(function_tmpdir):
    sim = _wel_sim(function_tmpdir, [_wel(filename="same.wel"), _wel(filename="same.wel")])
    with pytest.raises(ValueError, match="same.wel is the file for both"):
        sim.write()
    assert not (function_tmpdir / "mfsim.nam").exists()


def test_filename_collision_case_insensitive(function_tmpdir):
    sim = _wel_sim(function_tmpdir, [_wel(filename="same.wel"), _wel(filename="SAME.wel")])
    with pytest.raises(ValueError, match="is the file for both"):
        sim.write()


@pytest.mark.parametrize(
    "names, message",
    [
        (["n" * 17], "Wel 'n{17}' has a name longer than 16 characters"),
        (["\u00f1" * 9], "longer than 16 characters"),  # MF6 counts bytes
        (["a b"], "Wel 'a b' has a space in its name"),
        (["North", "north"], "Wel 'North' and Wel 'north' have the same name"),
    ],
)
def test_write_checks_package_names(function_tmpdir, names, message):
    """Writing raises for a name MF6 can't read, before writing anything. A
    name set after loading or attaching is checked too."""
    wels = [_wel(filename=f"{i}.wel") for i in range(len(names))]
    sim = _wel_sim(function_tmpdir, wels)
    for wel, name in zip(wels, names):
        wel.name = name
    with pytest.raises(ValueError, match=message):
        sim.write()
    assert not (function_tmpdir / "mfsim.nam").exists()
    with pytest.raises(ValueError, match=message):
        sim["model"].write()


@pytest.mark.parametrize("name", ["n" * 17, "a b"])
def test_write_checks_model_names(function_tmpdir, name):
    sim = _wel_sim(function_tmpdir, [_wel()])
    sim["model"].name = name
    with pytest.raises(ValueError, match=f"Gwf '{name}' has a"):
        sim.write()


def test_write_allows_names_mf6_reads(function_tmpdir):
    """MF6 only needs a name without spaces or a namesake for packages a
    model can have several of, and never reads a solution's."""
    sim = _wel_sim(function_tmpdir, [_wel(name="w" * 16)])
    sim["model"].dis.name = "the grid"
    sim["model"].ic.name = "W" * 16
    sim.solutiongroup[0].name = "a long solution name"
    sim.write()


def test_dims_dont_come_from_rows():
    """Resolving dimensions doesn't look through period data, which would
    make a package with many periods slow to make: it's done for each."""

    class Rows(list):
        looked = 0

        def __getattribute__(self, name):
            if name == "get_dims":
                Rows.looked += 1
            return super().__getattribute__(name)

    chd = Chd()
    chd.__dict__["_stress_period_data"] = {0: Rows()}
    assert chd.resolve_dims("ncelldim") == {}
    assert Rows.looked == 0


def test_unresolvable_dimensions_raise_on_write(function_tmpdir):
    """A model with no grid package can't size its arrays: writing the
    simulation checks every array's shape first, and writes nothing."""
    sim = Simulation(
        name="sim",
        workspace=function_tmpdir,
        tdis=Tdis(nper=1),
        models=[Gwf(name="model", npf=Npf(k=[1.0, 2.0]), ic=Ic())],
        solutiongroup=[Ims()],
    )
    with pytest.raises(ValueError, match="Unresolvable dimensions: .*Npf.*'nodes'"):
        sim.write()
    assert not (function_tmpdir / "mfsim.nam").exists()


@pytest.mark.parametrize(
    "kper, match",
    [
        (-1, "period -1 is negative"),
        (np.datetime64("2000-01-01"), r"period np.datetime64\('2000-01-01'\) isn't an integer"),
        ("0", "period '0' isn't an integer"),
    ],
)
def test_bad_period_key_raises_on_write(function_tmpdir, kper, match):
    from flopy4.mf6.gwf import Wel

    sim = _wel_sim(function_tmpdir, [Wel(stress_period_data={kper: [((0, 0, 0), -1.0)]})])
    with pytest.raises(ValueError, match=f"Wel.stress_period_data: {match}"):
        sim.write()


def test_period_key_past_nper_warns_on_write(function_tmpdir):
    """MF6's period loop stops at NPER and never reads a later block, so
    this is a warning, not an error -- see Package._check_periods."""
    from flopy4.mf6.gwf import Wel

    sim = _wel_sim(function_tmpdir, [Wel(stress_period_data={1: [((0, 0, 0), -1.0)]})])
    with pytest.warns(
        UserWarning, match=r"Wel.stress_period_data: MF6 period 2 is past NPER \(1\)"
    ):
        sim.write()


@pytest.mark.parametrize(
    "kper, match",
    [
        (-1, "period -1 is negative"),
        (np.datetime64("2000-01-01"), r"period np.datetime64\('2000-01-01'\) isn't an integer"),
    ],
)
def test_bad_period_word_key_raises_on_write(function_tmpdir, kper, match):
    """The keys of a word per period (STO's) are checked as a list's are."""
    from flopy4.mf6.gwf import Sto

    sim = _wel_sim(function_tmpdir, [])
    sim["model"].sto = Sto(stress_period_data={kper: "steady-state"})
    with pytest.raises(ValueError, match=f"Sto.stress_period_data: {match}"):
        sim.write()


def test_period_word_past_nper_warns_on_write(function_tmpdir):
    from flopy4.mf6.gwf import Sto

    sim = _wel_sim(function_tmpdir, [])
    sim["model"].sto = Sto(stress_period_data={0: "steady-state", 1: "transient"})
    with pytest.warns(
        UserWarning, match=r"Sto.stress_period_data: MF6 period 2 is past NPER \(1\)"
    ):
        sim.write()


def test_period_array_past_nper_warns_on_write(function_tmpdir):
    from flopy4.mf6.gwf import Rcha

    sim = _wel_sim(function_tmpdir, [])
    sim["model"].rch = [Rcha(recharge={0: 0.1, 1: 0.2})]
    with pytest.warns(UserWarning, match=r"Rcha.recharge: MF6 period 2 is past NPER \(1\)"):
        sim.write()


def test_period_key_numpy_integer_writes(function_tmpdir):
    from flopy4.mf6.gwf import Wel

    wel = Wel(stress_period_data={np.int64(0): [((0, 0, 0), -1.0)]})
    _wel_sim(function_tmpdir, [wel]).write()
    assert "BEGIN PERIOD 1" in (function_tmpdir / "model.wel-1.wel").read_text()


@pytest.mark.parametrize("how", ["init", "setter"])
def test_bare_list_is_period_0(function_tmpdir, how):
    """A list without periods is period 0's, filled forward."""
    from flopy4.mf6.gwf import Wel

    rows = [((0, 0, 0), -1.0)]
    if how == "init":
        wel = Wel(stress_period_data=rows)
    else:
        wel = Wel(stress_period_data={1: [((0, 0, 1), -2.0)]})
        wel.stress_period_data = rows
    assert list(wel.stress_period_data) == [0]
    assert wel.stress_period_data[0][0].q == -1.0
    _wel_sim(function_tmpdir, [wel]).write()
    text = (function_tmpdir / "model.wel-1.wel").read_text()
    assert text.count("BEGIN PERIOD") == 1
    assert "BEGIN PERIOD 1" in text


@pytest.mark.parametrize("periods", [None, {}, {0: []}])
def test_list_package_without_rows_runs(function_tmpdir, periods):
    """MF6 needs a MAXBOUND of at least 1, even with no rows to count."""
    from flopy4.mf6.gwf import Wel

    sim = _wel_sim(function_tmpdir, [Wel(stress_period_data=periods)])
    sim.write()
    assert "MAXBOUND 1" in (function_tmpdir / "model.wel-1.wel").read_text()
    sim.run()


def test_several_packages_of_a_type_write(function_tmpdir):
    from flopy4.mf6.gwf.chdg import Chdg

    sim = _wel_sim(function_tmpdir, [_wel(), _wel()])
    sim["model"].chd = [Chd(), Chdg()]
    sim.write()

    for name in ("model.wel-1.wel", "model.wel-2.wel", "model.chd-1.chd", "model.chd-1.chd"):
        assert (function_tmpdir / name).exists()


def _block_rows(workspace, block):
    """The rows between BEGIN/END `block` in `mfsim.nam`."""
    lines = [ln.strip().upper() for ln in (Path(workspace) / "mfsim.nam").read_text().splitlines()]
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"BEGIN {block}"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(f"END {block}"))
    raw = (Path(workspace) / "mfsim.nam").read_text().splitlines()
    return [ln.split() for ln in raw[start + 1 : end] if ln.strip()]


def _solutiongroup_rows(workspace):
    return _block_rows(workspace, "SOLUTIONGROUP")


def _small_gwf(**kwargs):
    gwf = Gwf(dis=Dis(nlay=1, nrow=2, ncol=2), **kwargs)
    Ic(parent=gwf)
    Npf(parent=gwf)
    return gwf


def test_solution_models_by_object_write(function_tmpdir):
    gwf = _small_gwf()
    ims = Ims(models=[gwf])
    sim = Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=function_tmpdir,
        models=[gwf],
        solutiongroup=[ims],
    )
    sim.write()

    assert gwf.name == "gwf-1"
    (row,) = _solutiongroup_rows(function_tmpdir)
    assert row[0] == "IMS6"
    assert row[2:] == ["gwf-1"]


def _write_sim(workspace, models, solutions):
    sim = Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=workspace,
        models=models,
        solutiongroup=solutions,
    )
    sim.write()
    return sim


def test_solution_models_by_name_write(function_tmpdir):
    _write_sim(function_tmpdir, [_small_gwf(name="flow")], [Ims(models=["flow"])])
    (row,) = _solutiongroup_rows(function_tmpdir)
    assert row[2:] == ["flow"]


def test_solution_models_load(function_tmpdir):
    """A loaded solution holds the loaded models, as a built one does."""
    _write_sim(function_tmpdir, [_small_gwf(name="flow")], [Ims(models=["FLOW"])])
    sim = Simulation.load(Path(function_tmpdir) / "mfsim.nam")
    (ims,) = sim.solutiongroup
    assert ims.models == [sim["flow"]]
    assert ims.models[0] is sim["flow"]
    assert sim["flow"].solution is ims


def test_solution_models_empty_model_by_name():
    """An empty model is falsy; it's still found by name."""
    gwf = Gwf(name="flow")
    ims = Ims(models=["flow"])
    Simulation(models=[gwf], solutiongroup=[ims])
    assert ims._solved_models()[0] is gwf
    assert gwf.solution is ims


def test_load_several_solution_groups(function_tmpdir):
    """Several solution groups load as they're written, each solution in
    its own group, not merged into one, which MF6 would run differently."""
    _write_sim(
        function_tmpdir,
        [_small_gwf(name="a"), _small_gwf(name="b")],
        [Ims(models=["a"]), Ims(models=["b"])],
    )
    nam = Path(function_tmpdir) / "mfsim.nam"
    text = nam.read_text()
    second = next(ln for ln in text.splitlines() if ln.split()[-1:] == ["b"] and "IMS6" in ln)
    text = text.replace(second + "\n", "")
    text += f"\nBEGIN SOLUTIONGROUP 2\n{second}\nEND SOLUTIONGROUP 2\n"
    nam.write_text(text)

    sim = Simulation.load(nam)
    assert [(sln.group, sln.models[0].name) for sln in sim.solutiongroup] == [(1, "a"), (2, "b")]


def test_solution_models_named_late(function_tmpdir):
    """A model's name is looked up when written, so one named after the
    solution was made (here, on attaching it) is written by that name."""
    first, second = _small_gwf(), _small_gwf()
    ims = Ims(models=[first, second])
    assert second.name is None
    _write_sim(function_tmpdir, [first, second], [ims])
    (row,) = _solutiongroup_rows(function_tmpdir)
    assert row[2:] == ["gwf-1", "gwf-2"]


def test_solution_models_default(function_tmpdir):
    """The only solution, listing no models, solves them all."""
    from flopy4.mf6.gwt import Dis as GwtDis
    from flopy4.mf6.gwt import Gwt

    gwt = Gwt(dis=GwtDis(nlay=1, nrow=2, ncol=2))
    ims = Ims()
    sim = _write_sim(function_tmpdir, [_small_gwf(), gwt], [ims])
    (row,) = _solutiongroup_rows(function_tmpdir)
    assert row[2:] == ["gwf-1", "gwt-1"]
    assert ims.models == []
    assert sim["gwt-1"].solution is ims


def test_solution_models_are_references():
    """Listing a model in a solution doesn't make the solution its parent,
    or rename it, built either way."""
    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf])
    sim = Simulation(models=[gwf], solutiongroup=[ims])
    assert gwf.parent is sim
    assert gwf.name == "flow"
    assert "flow" not in ims._children
    assert sim["flow"] is gwf

    sim = Simulation()
    gwf = Gwf(parent=sim)
    ims = Ims(parent=sim, models=gwf)
    assert ims.models == [gwf]
    assert gwf.parent is sim
    assert gwf.name == "gwf-1"
    assert gwf.solution is ims


def test_solution_joins_models_simulation(function_tmpdir):
    """A solution given no parent joins the simulation its models are in."""
    sim = Simulation(tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]), workspace=function_tmpdir)
    gwf = _small_gwf(parent=sim, name="flow")
    ims = Ims(models=[gwf])
    assert ims.parent is sim
    assert sim.solutiongroup == [ims]
    assert gwf.solution is ims
    sim.write()
    (row,) = _solutiongroup_rows(function_tmpdir)
    assert row[2:] == ["flow"]

    # nothing to join: models without a simulation, or names
    assert Ims(models=[Gwf()]).parent is None
    assert Ims(models=["flow"]).parent is None
    # a parent given wins
    other = Simulation()
    assert Ims(parent=other, models=[gwf]).parent is other
    assert len(sim.solutiongroup) == 1


def test_solution_models_in_different_simulations():
    a = Gwf(parent=Simulation(), name="a")
    b = Gwf(parent=Simulation(), name="b")
    with pytest.raises(ValueError, match="different simulations"):
        Ims(models=[a, b])


def test_solution_models_repr_eq():
    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf, "other"])
    assert "slnmnames=['flow', 'other']" in repr(ims)
    assert "Gwf(" not in repr(ims)
    assert ims == Ims(models=["flow", "other"])
    assert ims != Ims(models=["flow"])


def test_deepcopy_simulation():
    """A copied simulation is a copy throughout: its children's parents
    and its solutions' models are the copies, none the originals."""
    import copy

    gwf = Gwf(name="flow", dis=Dis(nlay=1, nrow=2, ncol=2))
    ic = Ic(parent=gwf)
    sim = Simulation(models=[gwf], solutiongroup=[Ims(models=[gwf])])
    clone = copy.deepcopy(sim)

    assert clone["flow"] is not gwf
    assert clone["flow"].parent is clone
    assert clone["flow"].ic is not ic
    assert clone["flow"].ic.parent is clone["flow"]
    assert clone.solutiongroup[0].models[0] is clone["flow"]
    assert clone["flow"].solution is clone.solutiongroup[0]
    # the original is untouched
    assert gwf.parent is sim
    assert sim.solutiongroup[0].models[0] is gwf


def test_deepcopy_references_any_order():
    """References are retargeted after the copy, so a solution copied
    before the models it refers to still gets their copies."""
    import copy

    gwf = Gwf(name="flow")
    sim = Simulation(models=[gwf], solutiongroup=[Ims(models=[gwf])])
    # copy the solution group first (fields are copied in __dict__ order)
    state = dict(sim.__dict__)
    sim.__dict__.clear()
    sim.__dict__["solutiongroup"] = state.pop("solutiongroup")
    sim.__dict__.update(state)
    clone = copy.deepcopy(sim)

    assert clone.solutiongroup[0].models[0] is clone["flow"]


def test_deepcopy_not_from_a_component():
    """A copy that doesn't start at the simulation has no copied
    simulation to retarget references in: a solution copied along with its
    model, in either order, refers to the original. (Copy the simulation
    instead.)"""
    import copy

    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf])
    Simulation(models=[gwf], solutiongroup=[ims])

    for copied in (copy.deepcopy([gwf, ims])[1], copy.deepcopy([ims, gwf])[0]):
        assert copied.models[0] is gwf


def test_pickle_simulation():
    """An unpickled simulation is whole: parents, and solutions' models,
    are its own."""
    import pickle

    gwf = Gwf(name="flow", dis=Dis(nlay=1, nrow=2, ncol=2))
    Ic(parent=gwf)
    sim = Simulation(models=[gwf], solutiongroup=[Ims(models=[gwf])])
    clone = pickle.loads(pickle.dumps(sim))

    assert clone["flow"].parent is clone
    assert clone["flow"].ic.parent is clone["flow"]
    assert clone.solutiongroup[0].models[0] is clone["flow"]
    assert clone["flow"].solution is clone.solutiongroup[0]


def test_pickle_child_detached():
    """An unpickled child is detached, as a deep copy is, and a solution
    refers to its models by name rather than taking them along."""
    import pickle

    gwf = Gwf(name="flow", dis=Dis(nlay=1, nrow=2, ncol=2))
    ims = Ims(models=[gwf])
    sim = Simulation(models=[gwf], solutiongroup=[ims])

    gwf2 = pickle.loads(pickle.dumps(gwf))
    assert gwf2.parent is None
    assert gwf2.dis.parent is gwf2
    ims2 = pickle.loads(pickle.dumps(ims))
    assert ims2.parent is None
    assert ims2.models == ["flow"]
    assert gwf.parent is sim
    assert ims.models == [gwf]


def test_copy_shallow():
    """A shallow copy shares everything and leaves the original alone."""
    import copy

    gwf = Gwf(name="flow", dis=Dis(nlay=1, nrow=2, ncol=2))
    sim = Simulation(models=[gwf])
    clone = copy.copy(gwf)

    assert clone.parent is sim
    assert clone.dis is gwf.dis
    assert gwf.dis.parent is gwf


def test_deepcopy_child_detached():
    """A copied child doesn't copy its parent: it comes out detached, with
    its own children copied and parented to it."""
    import copy

    sim = Simulation()
    gwf = Gwf(parent=sim, name="flow", dis=Dis(nlay=1, nrow=2, ncol=2))
    clone = copy.deepcopy(gwf)

    assert clone.parent is None
    assert clone.name == "flow"
    assert clone.dis is not gwf.dis
    assert clone.dis.parent is clone
    assert sim.models == [gwf]


def test_deepcopy_solution_keeps_models():
    """A lone copied solution refers to the original models: they're the
    simulation's, not the solution's, to copy. So it follows a rename."""
    import copy

    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf], outer_maximum=5)
    sim = Simulation(models=[gwf], solutiongroup=[ims])
    clone = copy.deepcopy(ims)

    assert clone.parent is None
    assert clone.models[0] is gwf
    assert clone.outer_maximum == 5
    assert sim.solutiongroup == [ims]
    gwf.name = "renamed"
    assert reference_names(clone.models) == ["renamed"]


@pytest.mark.parametrize("how", ["append", "setitem", "parent"])
def test_deepcopy_solution_joins_other_simulation(how):
    """A copy added to another simulation refers to that simulation's
    models of the same names, however it's added."""
    import copy

    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf], name="ims")
    Simulation(models=[gwf], solutiongroup=[ims])
    other_gwf = Gwf(name="flow")
    other = Simulation(models=[other_gwf])
    clone = copy.deepcopy(ims)
    if how == "append":
        other.solutiongroup.append(clone)
    elif how == "setitem":
        other["ims"] = clone
    else:
        clone.parent = other

    assert clone.parent is other
    assert clone.models[0] is other_gwf
    assert other_gwf.solution is clone
    assert ims.models[0] is gwf


def test_joining_simulation_keeps_unmatched_references():
    """A reference to a model the joined simulation has no model by the
    name of is kept, and is an error on write."""
    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf])
    Simulation(models=[gwf], solutiongroup=[ims])
    other = Simulation(models=[Gwf(name="other")])
    ims.parent = other

    assert ims.models[0] is gwf
    assert any("isn't in the simulation" in e for e in ims._reference_errors())


def test_solution_models_alias():
    """A solution's `slnmnames` (the DFN's name) is also `models`, in the
    constructor and as an attribute."""
    gwf, other = Gwf(name="flow"), Gwf(name="other")
    ims = Ims(models=[gwf])
    assert ims.slnmnames == ims.models == [gwf]
    ims.models = [other]
    assert ims.slnmnames[0] is other


def test_solution_models_to_xarray():
    gwf = Gwf(name="flow")
    ims = Ims(models=[gwf])
    Simulation(models=[gwf], solutiongroup=[ims])
    assert ims.to_xarray().attrs["slnmnames"] == ["flow"]


def test_solution_model_solution():
    gwf, other = Gwf(name="flow"), Gwf(name="other")
    assert gwf.solution is None
    ims = Ims(models=[gwf])
    sim = Simulation(models=[gwf, other], solutiongroup=[ims, Ims(models=[])])
    assert sim["flow"].solution is ims
    assert other.solution is None


@pytest.mark.parametrize(
    "build, match",
    [
        (
            lambda: ([_small_gwf(name="flow")], [Ims(models=["nope"])]),
            "refers to model 'nope' in slnmnames, which isn't in the simulation",
        ),
        (
            lambda: ([_small_gwf(name="a"), _small_gwf(name="b")], [Ims(models=["a"]), Ims()]),
            "'b' isn't solved",
        ),
        (
            lambda: ([_small_gwf(name="a")], [Ims(models=["a"]), Ims(models=["a"])]),
            "more than one",
        ),
    ],
    ids=["missing", "unsolved", "solved-twice"],
)
def test_solution_models_invalid(function_tmpdir, build, match):
    models, solutions = build()
    with pytest.raises(ValueError, match=match):
        _write_sim(function_tmpdir, models, solutions)
    assert not (Path(function_tmpdir) / "mfsim.nam").exists()


def test_solution_models_invalid_type(function_tmpdir):
    from flopy4.mf6.ems import Ems
    from flopy4.mf6.prt import Prt

    with pytest.raises(ValueError, match="EMS.*can't solve model 'flow'"):
        _write_sim(function_tmpdir, [_small_gwf(name="flow")], [Ems()])
    with pytest.raises(ValueError, match=r"\(EMS\) can't solve model 'flow' \(Gwf\)"):
        _write_sim(function_tmpdir, [_small_gwf(name="flow")], [Ems(models=["flow"])])
    assert Ims().solves(_small_gwf()) and not Ims().solves(Prt())
    assert Ems().solves(Prt()) and not Ems().solves(_small_gwf())


def test_solution_models_dangling(function_tmpdir):
    gwf = _small_gwf(name="flow")
    sim = Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=function_tmpdir,
        models=[gwf],
        solutiongroup=[Ims(models=[gwf])],
    )
    sim["flow"] = _small_gwf()
    with pytest.raises(
        ValueError, match="refers to model 'flow' in slnmnames, which isn't in the simulation"
    ):
        sim.write()


def _gwfgwf(**kwargs):
    from flopy4.mf6.exg.gwfgwf import Gwfgwf

    return Gwfgwf(exchangedata=[((0, 0, 1), (0, 0, 0), 1, 0.5, 0.5, 1.0)], **kwargs)


def test_exchange_models_by_object_write(function_tmpdir):
    """An exchange's models are written by name, looked up when written,
    so models named on attaching them are written by those names."""
    left, right = _small_gwf(), _small_gwf()
    exg = _gwfgwf(exgmnamea=left, exgmnameb=right)
    sim = Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=function_tmpdir,
        models=[left, right],
        exchanges=[exg],
        solutiongroup=[Ims()],
    )
    sim.write()

    (row,) = _block_rows(function_tmpdir, "EXCHANGES")
    assert row[0] == "GWF6-GWF6"
    assert row[2:] == ["gwf-1", "gwf-2"]
    assert "exgmnamea='gwf-1', exgmnameb='gwf-2'" in repr(exg)
    assert left.exchanges == [exg]
    assert right.exchanges == [exg]


def test_exchange_models_are_references():
    """Naming a model in an exchange doesn't make the exchange its
    parent; an exchange given no parent joins its models' simulation."""
    sim = Simulation()
    a, b = Gwf(parent=sim, name="a"), Gwf(parent=sim, name="b")
    exg = _gwfgwf(exgmnamea=a, exgmnameb=b)

    assert exg.parent is sim
    assert sim.exchanges == [exg]
    assert a.parent is sim
    assert a.name == "a"
    assert b.exchanges == [exg]
    assert Gwf().exchanges == []


def test_exchange_models_load(function_tmpdir):
    """A loaded exchange holds the loaded models, as a built one does."""
    Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=function_tmpdir,
        models=[_small_gwf(name="a"), _small_gwf(name="b")],
        exchanges=[_gwfgwf(exgmnamea="A", exgmnameb="b")],
        solutiongroup=[Ims()],
    ).write()
    sim = Simulation.load(Path(function_tmpdir) / "mfsim.nam")
    (exg,) = sim.exchanges
    assert exg.exgmnamea is sim["a"]
    assert exg.exgmnameb is sim["b"]


def _gwfgwt(**kwargs):
    from flopy4.mf6.exg.gwfgwt import Gwfgwt

    return Gwfgwt(**kwargs)


@pytest.mark.parametrize(
    "build, match",
    [
        (lambda a, b: _gwfgwf(exgmnamea="a"), "has no exgmnameb"),
        (
            lambda a, b: _gwfgwf(exgmnamea="a", exgmnameb="nope"),
            "refers to model 'nope' in exgmnameb",
        ),
        (
            lambda a, b: _gwfgwt(exgmnamea=a, exgmnameb=b),
            r"\(Gwfgwt\) needs a GWT model b, not 'b' \(Gwf\)",
        ),
    ],
    ids=["missing", "unknown", "wrong-type"],
)
def test_exchange_models_invalid(function_tmpdir, build, match):
    a, b = _small_gwf(name="a"), _small_gwf(name="b")
    sim = Simulation(
        tdis=Time(perlen=[1.0], nstp=[1], tsmult=[1.0]),
        workspace=function_tmpdir,
        models=[a, b],
        exchanges=[build(a, b)],
        solutiongroup=[Ims()],
    )
    with pytest.raises(ValueError, match=match):
        sim.write()


@pytest.mark.parametrize(
    "exchange, types",
    [("Gwfgwt", ("gwf", "gwt")), ("Gwfprt", ("gwf", "prt")), ("Chfgwf", ("chf", "gwf"))],
)
def test_exchange_model_types(exchange, types):
    import flopy4.mf6.exg as exg

    assert getattr(exg, exchange)().model_types == types


def test_exchange_model_must_be_component_or_name():
    with pytest.raises(TypeError, match="exgmnamea takes a component or a name, not int"):
        _gwfgwf(exgmnamea=1)
    exg = _gwfgwf()
    with pytest.raises(TypeError, match="exgmnameb takes a component or a name"):
        exg.exgmnameb = 1.0


def test_exchange_models_copy_and_pickle():
    """A copied or unpickled simulation's exchanges connect its own
    models; a lone copy keeps the originals, a lone unpickling names
    them."""
    import copy
    import pickle

    a, b = Gwf(name="a"), Gwf(name="b")
    exg = _gwfgwf(exgmnamea=a, exgmnameb=b)
    sim = Simulation(models=[a, b], exchanges=[exg])
    for clone in (copy.deepcopy(sim), pickle.loads(pickle.dumps(sim))):
        (cexg,) = clone.exchanges
        assert cexg.exgmnamea is clone["a"]
        assert cexg.exgmnameb is clone["b"]
    clone = copy.deepcopy(exg)
    assert (clone.exgmnamea, clone.exgmnameb) == (a, b)
    clone = pickle.loads(pickle.dumps(exg))
    assert (clone.exgmnamea, clone.exgmnameb) == ("a", "b")


def test_init_big_sim():
    # Large grid: verify tree attachment and that recarray SPD doesn't allocate full grid
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    grid = StructuredGrid(nlay=1, nrow=10000, ncol=10000)
    sim = Simulation(tdis=time)
    gwf = Gwf(parent=sim, dis=grid)
    ic = Ic(parent=gwf)
    oc = Oc(parent=gwf)
    npf = Npf(parent=gwf)
    chd = Chd(
        parent=gwf,
        stress_period_data={0: [[(0, 0, 0), 1.0], [(0, 9999, 9999), 0.0]]},
    )

    assert sim["gwf-1"] is gwf
    assert sim._children["gwf-1"] is gwf
    assert gwf.ic is ic
    assert gwf.oc is oc
    assert gwf.npf is npf
    assert gwf.chd[0] is chd

    # Without explicit dims, griddata scalars stay compact (no 100M allocation)
    assert sim["gwf-1"].npf.k == 1.0

    # SPD is a recarray with only 2 rows — no full-grid allocation
    spd = chd.stress_period_data[0]
    assert len(spd) == 2
    assert tuple(spd[0].cellid) == (0, 0, 0)
    assert float(spd[0].head) == 1.0
    assert tuple(spd[1].cellid) == (0, 9999, 9999)
    assert float(spd[1].head) == 0.0

    # test dictionary access/deletion
    assert gwf["npf"] is npf
    del gwf["npf"]
    assert "npf" not in gwf


def test_write_ascii(function_tmpdir):
    sim_name = "sim"
    gwf_name = "gwf"
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    ims = Ims(
        models=[gwf_name],
        outer_dvclose=1e-6,
        outer_maximum=100,
        inner_maximum=300,
        inner_dvclose=1e-6,
        linear_acceleration="cg",
    )
    dis = Dis(
        nlay=1,
        nrow=10,
        ncol=10,
        delr=1.0,
        delc=1.0,
        top=1.0,
        botm=0.0,
    )
    sim = Simulation(
        tdis=time,
        workspace=function_tmpdir,
        name=sim_name,
        solutiongroup=[ims],
    )
    gwf = Gwf(parent=sim, dis=dis, name=gwf_name)
    ic = Ic(parent=gwf)
    oc = Oc(parent=gwf)
    npf = Npf(parent=gwf)
    chd = Chd(parent=gwf, stress_period_data={0: [[(0, 0, 0), 1.0], [(0, 9, 9), 0.0]]})

    sim.write()

    files = list(Path(function_tmpdir).glob("*"))
    file_names = [f.name for f in files]
    assert "mfsim.nam" in file_names
    assert f"{sim_name}.tdis" in file_names
    assert f"{gwf_name}.nam" in file_names
    assert f"{gwf_name}.dis" in file_names
    assert f"{gwf_name}.ic" in file_names
    assert f"{gwf_name}.oc" in file_names
    assert f"{gwf_name}.npf" in file_names
    assert f"{gwf_name}.chd-1.chd" in file_names


def test_to_dict_fields():
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    grid = StructuredGrid(nlay=1, nrow=10, ncol=10)
    dims = {
        "nlay": grid.nlay,
        "nrow": grid.nrow,
        "ncol": grid.ncol,
        "nper": time.nper,
        "nodes": grid.nnodes,
    }

    chd = Chd(dims=dims, stress_period_data={0: [[(0, 0, 0), 1.0], [(0, 9, 9), 0.0]]})
    result = chd.to_dict()

    assert "stress_period_data" in result
    assert 0 in result["stress_period_data"]
    assert result["stress_period_data"][0][0].head == 1.0
    assert result["stress_period_data"][0][1].head == 0.0

    npf = Npf(dims=dims, k=5.0)
    result = npf.to_dict()

    assert "filename" not in result
    assert "k" in result
    assert "icelltype" in result
    assert "k33" in result
    assert np.array_equal(result["k"], np.full(100, 5.0))


def test_to_dict_blocks():
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    grid = StructuredGrid(nlay=1, nrow=10, ncol=10)
    dims = {
        "nlay": grid.nlay,
        "nrow": grid.nrow,
        "ncol": grid.ncol,
        "nper": time.nper,
        "nodes": grid.nnodes,
    }

    chd = Chd(
        dims=dims,
        print_flows=True,
        stress_period_data={0: [[(0, 0, 0), 1.0], [(0, 9, 9), 0.0]]},
    )
    result = chd.to_dict(blocks=True)

    assert "options" in result
    assert "period" in result
    assert "print_flows" in result["options"]
    assert result["options"]["print_flows"] is True
    assert "stress_period_data" in result["period"]
    assert result["period"]["stress_period_data"][0][0].head == 1.0
    assert result["period"]["stress_period_data"][0][1].head == 0.0

    npf = Npf(dims=dims, save_flows=True, k=2.0)
    result = npf.to_dict(blocks=True)

    assert "options" in result
    assert "griddata" in result
    assert "save_flows" in result["options"]
    assert result["options"]["save_flows"] is True
    assert "k" in result["griddata"]
    assert np.array_equal(result["griddata"]["k"], np.full(100, 2.0))


def test_to_dict_on_component():
    dims = {
        "nper": 1,
        "nlay": 1,
        "nrow": 2,
        "ncol": 2,
        "nodes": 4,
    }
    dis = Dis(dims=dims)
    result = dis.to_dict()

    assert "filename" not in result
    assert "nlay" in result


def test_to_dict_on_context():
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    ims = Ims(
        models=["gwf"],
        outer_dvclose=1e-6,
        outer_maximum=100,
        inner_maximum=300,
        inner_dvclose=1e-6,
        linear_acceleration="cg",
    )
    sim = Simulation(tdis=time, solutiongroup=[ims])

    result = sim.to_dict()

    assert "filename" not in result
    assert "workspace" not in result
    assert "tdis" in result


def test_to_dict_with_strict_excludes_fields_without_block_metadata():
    dims = {
        "nper": 1,
        "nlay": 1,
        "nrow": 2,
        "ncol": 2,
        "nodes": 4,
    }
    dis = Dis(dims=dims)
    result = dis.to_dict(strict=True)

    assert "nlay" in result
    assert "nrow" in result
    assert "ncol" in result
    assert "nodes" not in result


def test_tdis_from_timestamps():
    tdis = Tdis.from_timestamps(["2020-01-01", "2020-01-05", "2020-01-15"], nstp=5, tsmult=1.2)

    assert tdis.nper == 2
    assert tdis.time_units == "days"
    assert tdis.start_date_time == "2020-01-01T00:00:00"
    time = tdis.to_time()
    np.testing.assert_array_equal(time.perlen, [4.0, 10.0])
    np.testing.assert_array_equal(time.nstp, [5, 5])
    np.testing.assert_array_equal(time.tsmult, [1.2, 1.2])
    assert Tdis.from_time(time).perioddata == tdis.perioddata


def test_to_xarray_on_component():
    tdis = Tdis.from_timestamps(["2020-01-01", "2020-01-05", "2020-01-15"], nstp=5, tsmult=1.2)
    ds = tdis.to_xarray()
    assert isinstance(ds, xr.Dataset)
    assert isinstance(ds.kper, xr.DataArray)
    assert np.array_equal(ds.kper, [0, 1])
    assert ds.attrs["start_date_time"] == pd.Timestamp("2020-01-01")


def test_to_xarray_on_context(function_tmpdir):
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    ims = Ims(
        models=["gwf"],
        outer_dvclose=1e-6,
        outer_maximum=100,
        inner_maximum=300,
        inner_dvclose=1e-6,
        linear_acceleration="cg",
    )
    sim = Simulation(tdis=time, solutiongroup=[ims], workspace=function_tmpdir)
    dt = sim.to_xarray()
    assert isinstance(dt, xr.DataTree)
    assert isinstance(dt.kper, xr.DataArray)
    assert np.array_equal(dt.kper, [0])
    assert dt.attrs["filename"] == Path("mfsim.nam")
    assert dt.attrs["workspace"] == Path(function_tmpdir)


def test_grid_coordinate_indexing():
    """Test that grid data can be indexed using x, y, z world coordinates."""
    # Create a simple structured grid with uniform elevation
    grid = StructuredGrid(
        nlay=3,
        nrow=10,
        ncol=10,
        delr=100.0,  # 100 m cell width
        delc=100.0,  # 100 m cell height
        top=100.0,
        botm=[0.0, -50.0, -100.0],
    )

    # Test that world coordinates are present
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords

    # Test coordinate shapes
    # x and y are 1D (one value per column/row)
    # z is 3D (one value per cell, since each cell can have different elevation)
    assert grid.dataset.coords["x"].shape == (10,)  # 1D: ncol
    assert grid.dataset.coords["y"].shape == (10,)  # 1D: nrow
    assert grid.dataset.coords["z"].shape == (3, 10, 10)  # 3D: (nlay, nrow, ncol)

    # Test coordinate values
    # X coordinates should be cell centers: 50, 150, 250, ..., 950
    expected_x = np.array([50.0, 150.0, 250.0, 350.0, 450.0, 550.0, 650.0, 750.0, 850.0, 950.0])
    np.testing.assert_allclose(grid.dataset.coords["x"].values, expected_x)

    # Y coordinates should be cell centers from top: 950, 850, 750, ..., 50
    expected_y = np.array([950.0, 850.0, 750.0, 650.0, 550.0, 450.0, 350.0, 250.0, 150.0, 50.0])
    np.testing.assert_allclose(grid.dataset.coords["y"].values, expected_y)

    # Z coordinates should be cell centers (3D array)
    # With uniform top=100 and botm=[0, -50, -100], all cells in each layer have same z
    # Layer 0: (100 + 0) / 2 = 50
    # Layer 1: (0 + (-50)) / 2 = -25
    # Layer 2: (-50 + (-100)) / 2 = -75
    expected_z_layer0 = np.full((10, 10), 50.0)
    expected_z_layer1 = np.full((10, 10), -25.0)
    expected_z_layer2 = np.full((10, 10), -75.0)
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0], expected_z_layer0)
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1], expected_z_layer1)
    np.testing.assert_allclose(grid.dataset.coords["z"].values[2], expected_z_layer2)

    # Test coordinate-based selection using nearest
    # Select near x=250 (should get col=2, which has x=250)
    botm_at_x250 = grid.botm.sel(x=250.0, method="nearest")
    assert botm_at_x250.shape == (3, 10)  # (nlay, nrow)

    # Select near y=650 (should get row=3, which has y=650)
    botm_at_y650 = grid.botm.sel(y=650.0, method="nearest")
    assert botm_at_y650.shape == (3, 10)  # (nlay, ncol)

    # Test combined x,y selection
    botm_at_point = grid.botm.sel(x=250.0, y=650.0, method="nearest")
    assert botm_at_point.shape == (3,)  # Just the layer dimension remains

    # Verify the value makes sense: col=2, row=3 -> botm[0,3,2] = 0.0
    expected_botm = np.array([0.0, -50.0, -100.0])
    np.testing.assert_allclose(botm_at_point.values, expected_botm)


def test_grid_coordinate_indexing_variable_topography():
    """Test that z coordinates properly handle variable topography."""
    # Create a grid with variable topography using arrays
    nlay, nrow, ncol = 3, 10, 10

    # Create a sloping top surface (higher in the west, lower in the east)
    top = np.linspace(100.0, 50.0, ncol)  # Varies with column
    top = np.tile(top, (nrow, 1))  # Same for all rows

    # Create layer bottoms with uniform thickness
    botm = np.zeros((nlay, nrow, ncol))
    botm[0] = top - 50.0  # Layer 0: 50m thick
    botm[1] = botm[0] - 50.0  # Layer 1: 50m thick
    botm[2] = botm[1] - 50.0  # Layer 2: 50m thick

    # Need to provide delr/delc as arrays when using 2D/3D top/botm
    delr = np.full(ncol, 100.0)
    delc = np.full(nrow, 100.0)

    grid = StructuredGrid(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=delr,
        delc=delc,
        top=top,
        botm=botm,
    )

    # Test that world coordinates are present and have correct shapes
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords
    assert grid.dataset.coords["x"].shape == (10,)
    assert grid.dataset.coords["y"].shape == (10,)
    assert grid.dataset.coords["z"].shape == (3, 10, 10)

    # Verify z coordinates vary with column (due to sloping top)
    # Column 0: top=100, layer 0 center = (100 + 50) / 2 = 75
    # Column 9: top=50, layer 0 center = (50 + 0) / 2 = 25
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0, 0, 0], 75.0, rtol=1e-5)
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0, 0, 9], 25.0, rtol=1e-5)

    # Layer 1 centers
    # Column 0: (50 + 0) / 2 = 25
    # Column 9: (0 + (-50)) / 2 = -25
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1, 0, 0], 25.0, rtol=1e-5)
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1, 0, 9], -25.0, rtol=1e-5)

    # Verify z is constant across rows (since top only varies with column)
    for row in range(nrow):
        np.testing.assert_allclose(
            grid.dataset.coords["z"].values[:, row, :],
            grid.dataset.coords["z"].values[:, 0, :],
            rtol=1e-10,
        )


def test_grid_coordinates_match_legacy():
    """Test that our x, y, z coordinates match the legacy grid's cell centers."""
    # Create a grid with variable topography to thoroughly test z coordinates
    nlay, nrow, ncol = 3, 10, 10

    delr = np.full(ncol, 100.0)
    delc = np.full(nrow, 100.0)
    top = np.linspace(100.0, 50.0, ncol)
    top = np.tile(top, (nrow, 1))
    botm = np.zeros((nlay, nrow, ncol))
    botm[0] = top - 50.0
    botm[1] = botm[0] - 50.0
    botm[2] = botm[1] - 50.0

    grid = StructuredGrid(delr=delr, delc=delc, top=top, botm=botm)

    # Get legacy cell centers
    legacy_xyz = grid.xyzcellcenters
    legacy_x = legacy_xyz[0]  # Shape: (nrow, ncol)
    legacy_y = legacy_xyz[1]  # Shape: (nrow, ncol)
    legacy_z = legacy_xyz[2]  # Shape: (nlay, nrow, ncol)

    # Get our coordinates
    our_x = grid.dataset.coords["x"].values  # Shape: (ncol,)
    our_y = grid.dataset.coords["y"].values  # Shape: (nrow,)
    our_z = grid.dataset.coords["z"].values  # Shape: (nlay, nrow, ncol)

    # Compare x coordinates
    # Legacy x is 2D (nrow, ncol) where each row should have identical x values
    # Our x is 1D (ncol,) - the unique x values
    for row in range(nrow):
        np.testing.assert_allclose(
            legacy_x[row, :], our_x, rtol=1e-10, err_msg=f"X coordinates don't match for row {row}"
        )

    # Compare y coordinates
    # Legacy y is 2D (nrow, ncol) where each column should have identical y values
    # Our y is 1D (nrow,) - the unique y values
    for col in range(ncol):
        np.testing.assert_allclose(
            legacy_y[:, col],
            our_y,
            rtol=1e-10,
            err_msg=f"Y coordinates don't match for column {col}",
        )

    # Compare z coordinates
    # Both are 3D (nlay, nrow, ncol) - direct comparison
    np.testing.assert_allclose(
        legacy_z, our_z, rtol=1e-10, err_msg="Z coordinates don't match legacy zcellcenters"
    )


def test_grid_coordinate_indexing_in_dis():
    """Test that Dis package data also has coordinate indexing."""
    time = Time(perlen=[1.0], nstp=[1])
    # Dis expects properly-shaped arrays, not scalars
    nlay, nrow, ncol = 2, 5, 5
    dis = Dis(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=np.full(ncol, 10.0),
        delc=np.full(nrow, 10.0),
        top=np.full((nrow, ncol), 10.0),
        botm=np.array([np.full((nrow, ncol), 0.0), np.full((nrow, ncol), -10.0)]),
    )

    # Convert to grid to access coordinates
    grid = dis.to_grid()

    # Test that coordinates are available
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords

    # Test coordinate-based selection on botm
    # X coordinates: 5, 15, 25, 35, 45
    botm_near_x15 = grid.botm.sel(x=15.0, method="nearest")
    assert botm_near_x15.shape == (2, 5)  # (nlay, nrow)

    # Y coordinates: 45, 35, 25, 15, 5
    botm_near_y25 = grid.botm.sel(y=25.0, method="nearest")
    assert botm_near_y25.shape == (2, 5)  # (nlay, ncol)


def test_grid_coordinate_indexing_in_disv():
    """Test that Dis package data also has coordinate indexing."""
    time = Time(perlen=[1.0], nstp=[1])
    # Dis expects properly-shaped arrays, not scalars
    nlay, ncpl, nvert = 3, 9, 16
    top = np.ones((ncpl), dtype=float) * 0.0
    botm = np.stack([np.full((ncpl), val) for val in [-10.0, -20.0, -30.0]])

    cells = [
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [4, 5, 9, 8],
        [5, 6, 10, 9],
        [6, 7, 11, 10],
        [8, 9, 13, 12],
        [9, 10, 14, 13],
        [10, 11, 15, 14],
    ]

    cell2d = []
    xc = 1.00000005e08
    yc = 1.00000025e08
    for n in range(ncpl):
        cell2d.append(
            Disv.Cell2d(
                n,
                xc + (10.0 * n),
                yc - (10.0 * n),
                4,
                tuple(cells[n]),
            )
        )

    dis = Disv(
        nlay=nlay,
        ncpl=ncpl,
        nvert=nvert,
        top=top,
        botm=botm,
        idomain=1,
        vertices=dict(
            iv=np.arange(0, nvert, dtype=int),
            xv=np.concatenate(
                [
                    np.array([1.00000000e08, 1.00000010e08, 1.00000020e08, 1.00000030e08])
                    for i in range(4)
                ]
            ),
            yv=np.concatenate(
                [
                    np.array([1.00000030e08, 1.00000030e08, 1.00000030e08, 1.00000030e08])
                    - float(10 * (i % 4))
                    for i in range(4)
                ]
            ),
        ),
        cell2d=cell2d,
    )

    # Convert to grid to access coordinates
    grid = dis.to_grid()

    # Test that coordinates are available
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords

    # Test coordinate-based selection on botm
    botm_near_x = grid.botm.sel(x=100000005, method="nearest")
    assert botm_near_x.shape == (3,)  # (nlay,)

    botm_near_y = grid.botm.sel(y=100000005, method="nearest")
    assert botm_near_y.shape == (3,)  # (nlay,)


def test_grid_merges_with_npf():
    """A grid's dataset merges with NPF's, whose k is hydraulic conductivity."""
    dims = {"nlay": 1, "nrow": 2, "ncol": 2, "nodes": 4}
    grid = StructuredGrid(nlay=1, nrow=2, ncol=2, delr=10.0, delc=10.0, top=0.0, botm=[-1.0])
    ds = xr.merge([grid.dataset, Npf(dims=dims, k=2.0).to_xarray()])
    assert ds["k"].dims == ("layer", "row", "col")
    assert ds["k"].sel(x=5.0, y=15.0).item() == 2.0


def test_grid_dimensions_only():
    """Test grid creation with only dimensions (no spatial data)."""
    grid = StructuredGrid(nlay=3, nrow=5, ncol=5)

    # Should have index-based coordinates
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords
    assert not {"k", "i", "j"} & set(grid.dataset.coords)  # positions are the indices
    assert dict(grid.dataset.sizes) == {"layer": 3, "row": 5, "col": 5}
    assert grid.dims == {"nlay": 3, "nrow": 5, "ncol": 5, "ncpl": 25, "nodes": 75}

    # Check shapes
    assert grid.dataset.coords["x"].shape == (5,)
    assert grid.dataset.coords["y"].shape == (5,)
    assert grid.dataset.coords["z"].shape == (3, 5, 5)

    # Check that x, y, z are index-based (0, 1, 2, ...)
    # When no spatial data is provided, coordinates are simple indices
    np.testing.assert_array_equal(grid.dataset.coords["x"].values, [0.0, 1.0, 2.0, 3.0, 4.0])
    np.testing.assert_array_equal(grid.dataset.coords["y"].values, [0.0, 1.0, 2.0, 3.0, 4.0])
    np.testing.assert_array_equal(grid.dataset.coords["z"].values[0, :, :], np.full((5, 5), 0.0))
    np.testing.assert_array_equal(grid.dataset.coords["z"].values[1, :, :], np.full((5, 5), 1.0))
    np.testing.assert_array_equal(grid.dataset.coords["z"].values[2, :, :], np.full((5, 5), 2.0))


def test_grid_horizontal_spacing_only():
    """Test grid with horizontal spacing but default vertical structure."""
    grid = StructuredGrid(nlay=3, nrow=5, ncol=5, delr=100.0, delc=50.0)

    # Should have real x, y coordinates based on delr/delc
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords

    # X coordinates should be cell centers based on delr
    expected_x = [50.0, 150.0, 250.0, 350.0, 450.0]
    np.testing.assert_allclose(grid.dataset.coords["x"].values, expected_x)

    # Y coordinates should be cell centers based on delc
    expected_y = [225.0, 175.0, 125.0, 75.0, 25.0]
    np.testing.assert_allclose(grid.dataset.coords["y"].values, expected_y)

    # Z should still be index-based since no top/botm provided
    assert grid.dataset.coords["z"].shape == (3, 5, 5)


def test_grid_variable_spacing():
    """Test grid with variable delr and delc arrays."""
    nlay, nrow, ncol = 2, 4, 5

    # Variable column widths (narrower in middle)
    delr = np.array([100.0, 50.0, 50.0, 50.0, 100.0])
    # Variable row widths (narrower in middle)
    delc = np.array([80.0, 60.0, 60.0, 80.0])

    grid = StructuredGrid(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=delr,
        delc=delc,
        top=10.0,
        botm=[0.0, -10.0],
    )

    # Check x coordinates (cell centers)
    # Column 0: 0 to 100, center = 50
    # Column 1: 100 to 150, center = 125
    # Column 2: 150 to 200, center = 175
    # Column 3: 200 to 250, center = 225
    # Column 4: 250 to 350, center = 300
    expected_x = [50.0, 125.0, 175.0, 225.0, 300.0]
    np.testing.assert_allclose(grid.dataset.coords["x"].values, expected_x)

    # Check y coordinates (cell centers, from top)
    # Row 0: 0 to 80, center = 40 (but y is from top, so 280-40=240)
    # Row 1: 80 to 140, center = 110 (from top: 280-110=170)
    # Row 2: 140 to 200, center = 170 (from top: 280-170=110)
    # Row 3: 200 to 280, center = 240 (from top: 280-240=40)
    expected_y = [240.0, 170.0, 110.0, 40.0]
    np.testing.assert_allclose(grid.dataset.coords["y"].values, expected_y)


def test_grid_uniform_factory():
    """Test the uniform() factory method."""
    grid = StructuredGrid.uniform(
        nlay=3, nrow=10, ncol=10, delr=100.0, delc=50.0, top=20.0, thickness=5.0
    )

    # Check dimensions
    assert grid.nlay == 3
    assert grid.nrow == 10
    assert grid.ncol == 10

    # Check that top is correct
    assert grid.dataset["top"].shape == (10, 10)
    np.testing.assert_allclose(grid.dataset["top"].values, np.full((10, 10), 20.0))

    # Check that botm is correctly computed from thickness
    # Layer 0: top - thickness = 20 - 5 = 15
    # Layer 1: 15 - 5 = 10
    # Layer 2: 10 - 5 = 5
    assert grid.dataset["botm"].shape == (3, 10, 10)
    np.testing.assert_allclose(grid.dataset["botm"].values[0], np.full((10, 10), 15.0))
    np.testing.assert_allclose(grid.dataset["botm"].values[1], np.full((10, 10), 10.0))
    np.testing.assert_allclose(grid.dataset["botm"].values[2], np.full((10, 10), 5.0))

    # Check z coordinates (cell centers)
    # Layer 0: (20 + 15) / 2 = 17.5
    # Layer 1: (15 + 10) / 2 = 12.5
    # Layer 2: (10 + 5) / 2 = 7.5
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0], np.full((10, 10), 17.5))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1], np.full((10, 10), 12.5))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[2], np.full((10, 10), 7.5))

    # Check x, y coordinates
    assert grid.dataset.coords["x"].shape == (10,)
    assert grid.dataset.coords["y"].shape == (10,)
    # X: 50, 150, 250, ..., 950
    expected_x = np.arange(10) * 100.0 + 50.0
    np.testing.assert_allclose(grid.dataset.coords["x"].values, expected_x)


def test_grid_from_dis_factory():
    """Test the from_dis() factory method."""
    nlay, nrow, ncol = 2, 5, 5
    dis = Dis(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=np.full(ncol, 10.0),
        delc=np.full(nrow, 10.0),
        top=np.full((nrow, ncol), 10.0),
        botm=np.array([np.full((nrow, ncol), 0.0), np.full((nrow, ncol), -10.0)]),
    )

    # Use the classmethod factory
    grid = StructuredGrid.from_dis(dis)

    # Check that dimensions match
    assert grid.nlay == nlay
    assert grid.nrow == nrow
    assert grid.ncol == ncol

    # Check that spatial data matches
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords

    # Check z coordinates are cell centers
    # Layer 0: (10 + 0) / 2 = 5
    # Layer 1: (0 + (-10)) / 2 = -5
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0], np.full((5, 5), 5.0))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1], np.full((5, 5), -5.0))

    # Check that coordinate-based selection works
    botm_near_x15 = grid.botm.sel(x=15.0, method="nearest")
    assert botm_near_x15.shape == (2, 5)


def test_grid_from_disv_factory():
    """Test the from_dis() factory method."""
    nlay, ncpl, nvert = 3, 9, 16
    top = np.ones((ncpl), dtype=float) * 0.0
    botm = np.stack([np.full((ncpl), val) for val in [-10.0, -20.0, -30.0]])

    cells = [
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [4, 5, 9, 8],
        [5, 6, 10, 9],
        [6, 7, 11, 10],
        [8, 9, 13, 12],
        [9, 10, 14, 13],
        [10, 11, 15, 14],
    ]

    cell2d = []
    xc = 1.00000005e08
    yc = 1.00000025e08
    for n in range(ncpl):
        cell2d.append(
            Disv.Cell2d(
                n,
                xc + (10.0 * n),
                yc - (10.0 * n),
                4,
                tuple(cells[n]),
            )
        )

    dis = Disv(
        xorigin=200.0,
        yorigin=100.0,
        nlay=nlay,
        ncpl=ncpl,
        nvert=nvert,
        top=top,
        botm=botm,
        idomain=1,
        vertices=dict(
            iv=np.arange(0, nvert, dtype=int),
            xv=np.concatenate(
                [
                    np.array([1.00000000e08, 1.00000010e08, 1.00000020e08, 1.00000030e08])
                    for i in range(4)
                ]
            ),
            yv=np.concatenate(
                [
                    np.array([1.00000030e08, 1.00000030e08, 1.00000030e08, 1.00000030e08])
                    - float(10 * (i % 4))
                    for i in range(4)
                ]
            ),
        ),
        cell2d=cell2d,
    )

    # Use the classmethod factory
    kwargs = {}
    grid = VertexGrid.from_dis(dis, **kwargs)

    # Check that dimensions match
    assert grid.nlay == nlay
    assert grid.ncpl == ncpl
    assert grid.nvert == nvert
    np.testing.assert_allclose(
        np.array(grid._vertices, dtype=int)[:, 0], [v.iv for v in dis.vertices]
    )
    np.testing.assert_allclose(np.array(grid._vertices)[:, 1], [v.xv for v in dis.vertices])
    np.testing.assert_allclose(np.array(grid._vertices)[:, 2], [v.yv for v in dis.vertices])
    cell2d = []
    for i in range(len(dis.cell2d)):
        rec = [
            dis.cell2d[i].icell2d,
            dis.cell2d[i].xc,
            dis.cell2d[i].yc,
            len(dis.cell2d[i].icvert),
        ]
        for v in dis.cell2d[i].icvert:
            rec.append(v)
        cell2d.append(rec)
    assert grid.cell2d == cell2d

    # Check that spatial data matches
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords
    assert not {"k", "j", "icpl"} & set(grid.dataset.coords)
    assert grid.dataset["botm"].dims == ("layer", "cell")
    assert grid.dims == {"nlay": grid.nlay, "ncpl": grid.ncpl, "nodes": grid.nnodes}

    # Check z coordinates are cell centers
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0], np.full((ncpl), -5.0))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1], np.full((ncpl), -15.0))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[2], np.full((ncpl), -25.0))

    # Check that coordinate-based selection works
    botm_near_x = grid.botm.sel(x=100000205, method="nearest")
    assert botm_near_x.shape == (3,)


def test_ugrid_from_dis_factory():
    """Test the from_dis() factory method."""
    nlay, nrow, ncol = 2, 5, 5
    dis = Dis(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=np.full(ncol, 10.0),
        delc=np.full(nrow, 10.0),
        top=np.full((nrow, ncol), 10.0),
        botm=np.array([np.full((nrow, ncol), 0.0), np.full((nrow, ncol), -10.0)]),
    )

    # Use the classmethod factory
    grid = StructuredGrid.from_dis(dis)

    # Check that dimensions match
    assert grid.nlay == nlay
    assert grid.nrow == nrow
    assert grid.ncol == ncol

    # Check that spatial data matches
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords

    # Check z coordinates are cell centers
    # Layer 0: (10 + 0) / 2 = 5
    # Layer 1: (0 + (-10)) / 2 = -5
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0], np.full((5, 5), 5.0))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1], np.full((5, 5), -5.0))

    # Check that coordinate-based selection works
    botm_near_x15 = grid.botm.sel(x=15.0, method="nearest")
    assert botm_near_x15.shape == (2, 5)

    ugrid = grid.ugrid
    assert ugrid.n_face == nrow * ncol
    assert ugrid.n_node == (nrow + 1) * (ncol + 1)


def test_ugrid_from_disv_factory():
    """Test the from_dis() factory method."""
    import xugrid

    nlay, ncpl, nvert = 3, 9, 16
    top = np.ones((ncpl), dtype=float) * 0.0
    botm = np.stack([np.full((ncpl), val) for val in [-10.0, -20.0, -30.0]])

    cells = [
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [4, 5, 9, 8],
        [5, 6, 10, 9],
        [6, 7, 11, 10],
        [8, 9, 13, 12],
        [9, 10, 14, 13],
        [10, 11, 15, 14],
    ]

    # Cell centers for the 3x3 quad grid with vertices at
    # x=[1e8, 1e8+10, 1e8+20, 1e8+30], y=[1e8+30, 1e8+20, 1e8+10, 1e8]
    _base = 1.00000000e08
    _xc = [5.0, 15.0, 25.0, 5.0, 15.0, 25.0, 5.0, 15.0, 25.0]
    _yc = [25.0, 25.0, 25.0, 15.0, 15.0, 15.0, 5.0, 5.0, 5.0]
    cell2d = []
    for n in range(ncpl):
        cell2d.append(
            Disv.Cell2d(
                n,
                _base + _xc[n],
                _base + _yc[n],
                4,
                tuple(cells[n]),
            )
        )

    dis = Disv(
        xorigin=200.0,
        yorigin=100.0,
        nlay=nlay,
        ncpl=ncpl,
        nvert=nvert,
        top=top,
        botm=botm,
        idomain=1,
        vertices=dict(
            iv=np.arange(0, nvert, dtype=int),
            xv=np.concatenate(
                [
                    np.array([1.00000000e08, 1.00000010e08, 1.00000020e08, 1.00000030e08])
                    for i in range(4)
                ]
            ),
            yv=np.concatenate(
                [
                    np.array([1.00000030e08, 1.00000030e08, 1.00000030e08, 1.00000030e08])
                    - float(10 * (i % 4))
                    for i in range(4)
                ]
            ),
        ),
        cell2d=cell2d,
    )

    # Use the classmethod factory
    kwargs = {}
    grid = VertexGrid.from_dis(dis, **kwargs)

    # Check that dimensions match
    assert grid.nlay == nlay
    assert grid.ncpl == ncpl
    assert grid.nvert == nvert
    np.testing.assert_allclose(
        np.array(grid._vertices, dtype=int)[:, 0], [v.iv for v in dis.vertices]
    )
    np.testing.assert_allclose(np.array(grid._vertices)[:, 1], [v.xv for v in dis.vertices])
    np.testing.assert_allclose(np.array(grid._vertices)[:, 2], [v.yv for v in dis.vertices])
    cell2d = []
    for i in range(len(dis.cell2d)):
        rec = [
            dis.cell2d[i].icell2d,
            dis.cell2d[i].xc,
            dis.cell2d[i].yc,
            len(dis.cell2d[i].icvert),
        ]
        for v in dis.cell2d[i].icvert:
            rec.append(v)
        cell2d.append(rec)
    assert grid.cell2d == cell2d

    # Check that spatial data matches
    assert "x" in grid.dataset.coords
    assert "y" in grid.dataset.coords
    assert "z" in grid.dataset.coords
    assert not {"k", "j", "icpl"} & set(grid.dataset.coords)
    assert grid.dataset["botm"].dims == ("layer", "cell")
    assert grid.dims == {"nlay": grid.nlay, "ncpl": grid.ncpl, "nodes": grid.nnodes}

    # Check z coordinates are cell centers
    np.testing.assert_allclose(grid.dataset.coords["z"].values[0], np.full((ncpl), -5.0))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[1], np.full((ncpl), -15.0))
    np.testing.assert_allclose(grid.dataset.coords["z"].values[2], np.full((ncpl), -25.0))

    ugrid = grid.ugrid
    assert ugrid.n_face == ncpl
    assert ugrid.n_node == nvert

    udata = xugrid.UgridDataArray(xr.DataArray(dis.top, dims=(ugrid.face_dimension,)), grid=ugrid)

    face_ds = xr.Dataset({"top": (ugrid.face_dimension, dis.top)})
    udataset = xugrid.UgridDataset(face_ds, grids=ugrid)

    # drop global attributes, or filter?
    uds = udataset.drop_attrs()
    # uds.to_netcdf("./udataset.nc")


def test_ugrid_from_dis_uniform():
    """StructuredGrid.uniform().ugrid should have the correct face/node counts."""
    import xugrid

    nrow, ncol = 4, 6
    grid = StructuredGrid.uniform(nlay=2, nrow=nrow, ncol=ncol, delr=50.0, delc=50.0)
    ugrid = grid.ugrid
    assert isinstance(ugrid, xugrid.Ugrid2d)
    assert ugrid.n_face == nrow * ncol
    assert ugrid.n_node == (nrow + 1) * (ncol + 1)


def test_grid_with_idomain():
    """Test grid with idomain array."""
    nlay, nrow, ncol = 2, 5, 5

    # Create idomain with some inactive cells
    idomain = np.ones((nlay, nrow, ncol), dtype=int)
    idomain[0, 0, 0] = 0  # Inactive
    idomain[1, 2, 2] = -1  # Vertical pass-through

    grid = StructuredGrid(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=10.0,
        delc=10.0,
        top=10.0,
        botm=[0.0, -10.0],
        idomain=idomain,
    )

    # Check that idomain is in the dataset
    assert "idomain" in grid.dataset
    assert grid.dataset["idomain"].shape == (nlay, nrow, ncol)

    # Verify specific values
    assert grid.dataset["idomain"].values[0, 0, 0] == 0
    assert grid.dataset["idomain"].values[1, 2, 2] == -1
    assert grid.dataset["idomain"].values[0, 1, 1] == 1


def test_ncf_subpackage_write(function_tmpdir):
    """NCF subpackage file is written when attached to Dis."""
    nrow, ncol = 2, 3
    ncpl = nrow * ncol
    ncf = Ncf(
        ncpl=ncpl,
        latitude=np.array([35.1, 35.2, 35.3, 35.4, 35.5, 35.6]),
        longitude=np.array([-120.1, -120.2, -120.3, -120.4, -120.5, -120.6]),
    )
    ncf.filename = str(function_tmpdir / "gwf.dis.ncf")

    dis = Dis(nlay=1, nrow=nrow, ncol=ncol, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(function_tmpdir / "gwf.dis")
    dis.ncf = ncf
    dis.write()

    assert (function_tmpdir / "gwf.dis").exists()
    assert (function_tmpdir / "gwf.dis.ncf").exists()
    dis_text = (function_tmpdir / "gwf.dis").read_text()
    assert "NCF6 FILEIN gwf.dis.ncf" in dis_text


def test_ncf_subpackage_default_filename(function_tmpdir):
    """An NCF without a filename gets a default one, which DIS's record names."""
    ncf = Ncf(ncpl=2, latitude=[35.0, 36.0], longitude=[-120.0, -121.0])
    dis = Dis(nlay=1, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(function_tmpdir / "gwf.dis")
    dis.ncf = ncf
    assert ncf.filename == Path("gwf.ncf")

    with set_dir(function_tmpdir):
        dis.write()

    assert f"NCF6 FILEIN {ncf.filename.name}" in (function_tmpdir / "gwf.dis").read_text()


def test_several_packages_of_a_type_default_filenames():
    """Several packages of one type get a file each, named for the package;
    adding one doesn't change the others'."""
    gwf = Gwf(name="gwf")
    chd = Chd(parent=gwf, stress_period_data={0: [((0, 0, 0), 1.0)]})
    assert chd.default_filename() == "gwf.chd-1.chd"
    chd2 = Chd(parent=gwf, stress_period_data={0: [((0, 0, 1), 0.0)]})
    assert chd.default_filename() == "gwf.chd-1.chd"
    assert chd2.default_filename() == "gwf.chd-2.chd"


def test_ncf_subpackage_load(function_tmpdir):
    """Loading a DIS loads the NCF file its record names."""
    ncf = Ncf(ncpl=2, latitude=[35.0, 36.0], longitude=[-120.0, -121.0])
    ncf.filename = str(function_tmpdir / "gwf.dis.ncf")
    dis = Dis(nlay=1, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(function_tmpdir / "gwf.dis")
    dis.ncf = ncf
    dis.write()

    loaded = Dis.load(function_tmpdir / "gwf.dis")
    assert isinstance(loaded.ncf, Ncf)
    assert loaded.ncf.filename == Path("gwf.dis.ncf")
    np.testing.assert_array_equal(loaded.ncf.latitude, [35.0, 36.0])

    out = function_tmpdir / "out"
    out.mkdir()
    loaded.filename = out / "gwf.dis"
    loaded.ncf.filename = out / "gwf.dis.ncf"
    loaded.write()
    assert "NCF6 FILEIN gwf.dis.ncf" in (out / "gwf.dis").read_text()
    assert (out / "gwf.dis.ncf").read_text() == (function_tmpdir / "gwf.dis.ncf").read_text()


def test_ncf_subpackage_simulation_load(function_tmpdir):
    """A simulation's DIS loads its NCF from the simulation workspace."""
    ncf = Ncf(ncpl=3, latitude=[35.0, 35.5, 36.0], longitude=[-120.0, -120.5, -121.0])
    gwf = Gwf(
        dis=Dis(nlay=1, nrow=1, ncol=3, top=1.0, botm=[0.0], idomain=1, ncf=ncf),
        npf=Npf(k=2.0),
        ic=Ic(strt=1.0),
    )
    sim = Simulation(
        name="sim",
        workspace=function_tmpdir,
        tdis=Tdis(nper=1),
        models=[gwf],
        solutiongroup=[Ims(name="ims")],
    )
    sim.write()

    loaded = Simulation.load(function_tmpdir / "mfsim.nam")
    dis = loaded["gwf-1"].dis
    assert isinstance(dis.ncf, Ncf)
    assert dis.ncf.filename == ncf.filename
    np.testing.assert_array_equal(dis.ncf.latitude, ncf.latitude)


def test_ncf_subpackage_float_precision(function_tmpdir):
    """NCF lat/lon arrays are written with full float64 precision."""
    lat = 35.123456789012345
    lon = -120.987654321098765
    ncf = Ncf(ncpl=1, latitude=[lat], longitude=[lon])
    ncf.filename = str(function_tmpdir / "gwf.dis.ncf")

    dis = Dis(nlay=1, nrow=1, ncol=1, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(function_tmpdir / "gwf.dis")
    dis.ncf = ncf
    # even when the caller asks for rounding
    dis.write(context=WriteContext(float_precision=4))

    ncf_text = (function_tmpdir / "gwf.dis.ncf").read_text()
    assert repr(lat) in ncf_text
    assert repr(lon) in ncf_text


def test_ncf_wkt_write(function_tmpdir):
    """Ncf accepts a plain WKT string and writes it single-quoted in OPTIONS."""
    wkt = 'PROJCS["NAD83 / UTM zone 11N",GEOGCS["NAD83",DATUM["North_American_Datum_1983"]]]'
    ncf = Ncf(wkt=wkt)
    ncf.filename = str(function_tmpdir / "gwf.dis.ncf")

    ncf.write()

    ncf_text = (function_tmpdir / "gwf.dis.ncf").read_text()
    assert f"WKT '{wkt}'" in ncf_text


def test_ncf_from_grid_layered_mesh(function_tmpdir):
    """Ncf.from_grid(LAYERED_MESH) derives a WKT string from the grid's CRS."""
    grid = StructuredGrid(
        nlay=1,
        nrow=2,
        ncol=3,
        delr=1000.0,
        delc=1000.0,
        top=0.0,
        botm=[-10.0],
        xoff=573000.0,
        yoff=4100000.0,
        crs="EPSG:26911",
    )
    ncf = Ncf.from_grid(grid, NetCDFFormat.LAYERED_MESH)
    assert ncf.wkt is not None
    assert "NAD83" in ncf.wkt or "WGS 84" in ncf.wkt or "UTM" in ncf.wkt
    assert '"' in ncf.wkt
    assert ncf.crs_wkt is not None
    assert ncf.crs_wkt.startswith("PROJCRS")

    ncf.filename = str(function_tmpdir / "gwf.dis.ncf")
    ncf.write()
    ncf_text = (function_tmpdir / "gwf.dis.ncf").read_text()
    assert "WKT '" in ncf_text


def test_ncf_from_grid_no_crs():
    """Ncf.from_grid() warns and returns unconfigured Ncf when grid has no CRS."""
    grid = StructuredGrid(nlay=1, nrow=2, ncol=3, delr=1.0, delc=1.0, top=0.0, botm=[-1.0])
    with pytest.warns(UserWarning, match="no CRS"):
        ncf = Ncf.from_grid(grid, NetCDFFormat.LAYERED_MESH)
    assert ncf.wkt is None
    assert ncf.crs_wkt is None


def test_ncf_from_grid_structured(function_tmpdir):
    """Ncf.from_grid(STRUCTURED) embeds a WKT CRS string, same as LAYERED_MESH."""
    nrow, ncol = 2, 3
    grid = StructuredGrid(
        nlay=1,
        nrow=nrow,
        ncol=ncol,
        delr=1000.0,
        delc=1000.0,
        top=0.0,
        botm=[-10.0],
        xoff=573000.0,
        yoff=4100000.0,
        crs="EPSG:26911",
    )
    ncf = Ncf.from_grid(grid, NetCDFFormat.STRUCTURED)
    assert ncf.wkt is not None
    assert "26911" in ncf.wkt
    assert ncf.crs_wkt is not None
    assert ncf.crs_wkt.startswith("PROJCRS")
    assert ncf.latitude is None
    assert ncf.longitude is None


def test_ncf_from_grid_latlon(function_tmpdir):
    """Ncf.from_grid(..., latlon=True) derives lat/lon arrays and sets no wkt."""
    nrow, ncol = 2, 3
    grid = StructuredGrid(
        nlay=1,
        nrow=nrow,
        ncol=ncol,
        delr=1000.0,
        delc=1000.0,
        top=0.0,
        botm=[-10.0],
        xoff=573000.0,
        yoff=4100000.0,
        crs="EPSG:26911",
    )
    ncf = Ncf.from_grid(grid, NetCDFFormat.STRUCTURED, latlon=True)
    assert ncf.wkt is None
    assert ncf.crs_wkt is None
    assert ncf.latitude is not None
    assert ncf.longitude is not None
    assert ncf.ncpl == nrow * ncol
    assert len(ncf.latitude) == nrow * ncol
    # EPSG:26911 is UTM zone 11N — expect latitudes ~37° and longitudes ~-120°
    assert all(30 < lat < 45 for lat in np.asarray(ncf.latitude).ravel())
    assert all(-125 < lon < -115 for lon in np.asarray(ncf.longitude).ravel())


def test_ncf_from_grid_latlon_no_crs(function_tmpdir):
    """Ncf.from_grid(..., latlon=True) with no CRS warns and returns empty Ncf."""
    grid = StructuredGrid(
        nlay=1,
        nrow=2,
        ncol=3,
        delr=1000.0,
        delc=1000.0,
        top=0.0,
        botm=[-10.0],
        xoff=0.0,
        yoff=0.0,
    )
    import warnings

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        ncf = Ncf.from_grid(grid, NetCDFFormat.STRUCTURED, latlon=True)
    assert any("CRS" in str(warning.message) or "latlon" in str(warning.message) for warning in w)
    assert ncf.wkt is None
    assert ncf.crs_wkt is None
    assert ncf.latitude is None
    assert ncf.longitude is None


def test_ncf_from_grid_sets_both_wkt_versions(function_tmpdir):
    """Ncf.from_grid() always sets both wkt (WKT1) and crs_wkt (WKT2)."""
    grid = StructuredGrid(
        nlay=1,
        nrow=2,
        ncol=3,
        delr=1000.0,
        delc=1000.0,
        top=0.0,
        botm=[-10.0],
        xoff=573000.0,
        yoff=4100000.0,
        crs="EPSG:26911",
    )
    ncf = Ncf.from_grid(grid, NetCDFFormat.STRUCTURED)
    assert ncf.wkt is not None
    assert "26911" in ncf.wkt
    # WKT1 uses PROJCS keyword; WKT2 uses PROJCRS
    assert ncf.wkt.startswith("PROJCS")
    assert ncf.crs_wkt is not None
    assert "26911" in ncf.crs_wkt
    assert ncf.crs_wkt.startswith("PROJCRS")


# ---------------------------------------------------------------------------
# to_xarray / to_dataarray
# ---------------------------------------------------------------------------


def test_to_dataarray_standalone_structured():
    """Npf.to_dataarray() on a standalone package uses its own dims."""
    dims = {"nlay": 2, "nrow": 3, "ncol": 4, "nodes": 24}
    npf = Npf(dims=dims, k=1.5, k33=0.15)
    da = npf.to_dataarray("k")
    assert isinstance(da, xr.DataArray)
    assert da.dims == ("layer", "row", "col")
    assert da.shape == (2, 3, 4)
    assert np.allclose(da.values, 1.5)


def test_to_dataarray_standalone_vertex():
    """A DISV array's dims are (layer, cell), cell the cell within its layer."""
    dims = {"nlay": 2, "ncpl": 3, "nodes": 6}
    npf = Npf(dims=dims, k=1.5)
    da = npf.to_dataarray("k")
    assert da.dims == ("layer", "cell")
    assert da.shape == (2, 3)


def test_to_dataarray_cell_centers_structured():
    """A package in a model gets its cell centres from the model's DIS as x
    on col and y on row, indexed so it can be selected by them."""
    gwf = Gwf(
        dis=Dis(
            nlay=2,
            nrow=3,
            ncol=4,
            delr=10.0,
            delc=[1.0, 2.0, 3.0],
            xorigin=100.0,
            yorigin=50.0,
            top=1.0,
            botm=[0.0, -1.0],
        )
    )
    npf = Npf(parent=gwf, k=np.arange(24.0))
    da = npf.to_dataarray("k")
    assert da.dims == ("layer", "row", "col")
    assert da.x.dims == ("col",)
    assert da.y.dims == ("row",)
    assert np.allclose(da.x, [105.0, 115.0, 125.0, 135.0])
    assert np.allclose(da.y, [55.5, 54.0, 51.5])  # row 0 is the north edge
    assert da.sel(x=116.0, y=51.0, method="nearest").values.tolist() == [9.0, 21.0]
    assert "x" in gwf.dis.to_dataarray("botm").coords


def test_to_dataarray_cell_centers_vertex():
    """On a DISV grid, x and y are on the cell dim, from cell2d."""
    gwf = Gwf(
        dis=Disv(
            nlay=1,
            ncpl=2,
            nvert=6,
            xorigin=10.0,
            top=1.0,
            botm=[0.0],
            vertices=[
                Disv.Vertices(iv=i, xv=x, yv=y)
                for i, (x, y) in enumerate([(0, 0), (0, 1), (1, 1), (1, 0), (2, 1), (2, 0)])
            ],
            cell2d=[
                Disv.Cell2d(icell2d=0, xc=0.5, yc=0.5, icvert=(0, 1, 2, 3, 0)),
                Disv.Cell2d(icell2d=1, xc=1.5, yc=0.5, icvert=(3, 2, 4, 5, 3)),
            ],
        )
    )
    da = gwf.dis.to_dataarray("botm")
    assert da.dims == ("layer", "cell")
    assert da.x.dims == ("cell",)
    assert np.allclose(da.x, [10.5, 11.5])
    assert np.allclose(da.y, [0.5, 0.5])


def test_to_dataarray_cell_centers_structured_rotated():
    """A rotated grid's x/y are in its own frame, zero at the lower-left
    corner, as in MF6's netCDF output. The projection coordinate places
    them in the world: MF6 rotates the grid counter-clockwise by angrot
    degrees about its origin."""
    gwf = Gwf(
        dis=Dis(
            nlay=1,
            nrow=2,
            ncol=2,
            delr=1.0,
            delc=1.0,
            xorigin=10.0,
            yorigin=20.0,
            angrot=90.0,
            top=1.0,
            botm=[0.0],
        )
    )
    da = gwf.dis.to_dataarray("botm")
    assert da.x.dims == ("col",)
    assert np.allclose(da.x, [0.5, 1.5])
    assert np.allclose(da.y, [1.5, 0.5])
    assert "x" in da.indexes and "y" in da.indexes
    assert da.attrs["grid_mapping"] == "projection"
    assert da.projection.attrs == {"xorigin": 10.0, "yorigin": 20.0, "angrot": 90.0}
    # the cells' world coordinates, unindexed
    assert da.x_world.dims == ("row", "col")
    assert np.allclose(da.x_world, [[8.5, 8.5], [9.5, 9.5]])
    assert np.allclose(da.y_world, [[20.5, 21.5], [20.5, 21.5]])
    assert "x_world" not in da.indexes


def test_to_dataarray_cell_centers_structured_unrotated_no_world():
    """An unrotated grid's x/y are already world coordinates, so there are
    no separate world coordinates."""
    gwf = Gwf(dis=Dis(nlay=1, nrow=2, ncol=2, delr=1.0, delc=1.0, xorigin=10.0, botm=[0.0]))
    da = gwf.dis.to_dataarray("botm")
    assert "x_world" not in da.coords and "y_world" not in da.coords


def test_sel_world_rotated():
    """sel_world finds each cell of a rotated, non-uniform grid from its
    world centre, scalar or point-wise, or the nearest; without a method,
    the cell containing a point, even at the grid's corners despite
    rounding; and on an unrotated grid it's sel. da.grid.sel_world is
    sel_world."""
    from flopy4.mf6.utils.grid import sel_world, to_world

    gwf = Gwf(
        dis=Dis(
            nlay=1,
            nrow=3,
            ncol=3,
            delr=[1.0, 1.0, 4.0],
            delc=[2.0, 1.0, 1.0],
            xorigin=100.0,
            yorigin=200.0,
            angrot=30.0,
            botm=[0.0],
            idomain=np.arange(9).reshape(1, 3, 3),
        )
    )
    da = gwf.dis.to_dataarray("idomain")
    for row in range(3):
        for col in range(3):
            x, y = float(da.x_world[row, col]), float(da.y_world[row, col])
            assert sel_world(da, x, y).item() == 3 * row + col
            assert sel_world(da, x + 0.1, y, method="nearest").item() == 3 * row + col

    p = xr.DataArray([0, 2], dims="p")
    xw, yw = da.x_world.isel(row=p, col=p), da.y_world.isel(row=p, col=p)
    assert sel_world(da, xw, yw).squeeze().values.tolist() == [0, 8]

    # the accessor, on arrays and datasets
    assert da.grid.sel_world(xw, yw).identical(sel_world(da, xw, yw))
    ds = da.to_dataset(name="idomain")
    assert ds.grid.sel_world(xw, yw).identical(sel_world(ds, xw, yw))

    def at(x, y, **kwargs):
        wx, wy = to_world(x, y, 100.0, 200.0, 30.0)
        return sel_world(da, float(wx), float(wy), **kwargs).item()

    # just inside the wide column, nearer the narrow column's centre
    assert at(2.2, 3.5) == 2
    assert at(2.2, 3.5, method="nearest") == 1
    assert [at(0, 0), at(6, 0), at(0, 4), at(6, 4)] == [6, 8, 0, 2]
    with pytest.raises(KeyError):
        at(6.1, 1.0)

    # world ranges and lists aren't the grid's, so they say what to do
    with pytest.raises(ValueError, match="x_world"):
        sel_world(da, slice(100.0, 102.0), slice(200.0, 203.0))
    with pytest.raises(ValueError, match="DataArrays"):
        sel_world(da, xw.values.tolist(), yw.values.tolist())
    with pytest.raises(ValueError, match="DataArrays"):
        sel_world(da, xw.values, float(yw[0]))

    flat = Gwf(dis=Dis(nlay=1, nrow=2, ncol=2, delr=1.0, delc=1.0, xorigin=10.0, botm=[0.0]))
    da = flat.dis.to_dataarray("botm")
    assert sel_world(da, 10.6, 0.4, method="nearest").identical(
        da.sel(x=10.6, y=0.4, method="nearest")
    )


def test_to_dataarray_projection_crs():
    """With a CRS, the projection coordinate has the grid's CRS as
    crs_wkt, as MF6 writes it: wrapped with the rotation if rotated."""
    from pyproj import CRS

    kwargs = dict(nlay=1, nrow=2, ncol=2, delr=1.0, delc=1.0, botm=[0.0], crs="EPSG:26916")
    da = Gwf(dis=Dis(**kwargs)).dis.to_dataarray("botm")
    assert CRS.from_wkt(da.projection.attrs["crs_wkt"]) == CRS.from_epsg(26916)
    assert da.projection.attrs["grid_mapping_name"] == "transverse_mercator"

    da = Gwf(dis=Dis(xorigin=10.0, angrot=30.0, **kwargs)).dis.to_dataarray("botm")
    crs = CRS.from_wkt(da.projection.attrs["crs_wkt"])
    assert crs.is_derived
    assert crs.source_crs == CRS.from_epsg(26916)


def test_rotated_projection_survives_concat_and_netcdf(function_tmpdir):
    """A rotated array's projection and world coordinates survive concat
    along time, and a netCDF round trip, after which reindexing x/y lets
    sel_world select by world coordinates again."""
    from flopy4.mf6.utils.grid import index_xy, sel_world

    dis = Dis(
        nlay=1,
        nrow=2,
        ncol=3,
        delr=[1.0, 1.0, 4.0],
        delc=[2.0, 1.0],
        xorigin=100.0,
        yorigin=200.0,
        angrot=30.0,
        botm=[0.0],
        crs="EPSG:26916",
    )
    da = Gwf(dis=dis).dis.to_dataarray("botm").isel(layer=0)

    t = xr.concat([da.expand_dims(time=[0.0]), da.expand_dims(time=[1.0])], "time")
    assert t.projection.attrs == da.projection.attrs
    assert {"x", "y"} <= set(t.xindexes)
    assert t.x_world.dims == ("row", "col")

    path = Path(function_tmpdir) / "botm.nc"
    da.to_netcdf(path)
    with xr.open_dataarray(path) as r:
        r = index_xy(r.load())
    assert r.projection.attrs == da.projection.attrs
    assert r.attrs["grid_mapping"] == "projection"
    np.testing.assert_allclose(r.x_world, da.x_world)
    xw, yw = float(da.x_world[1, 2]), float(da.y_world[1, 2])
    assert sel_world(r, xw, yw).identical(sel_world(da, xw, yw))
    # cell sizes are saved, so the edges are back too
    assert r.xindexes["x"].equals(da.xindexes["x"])
    assert t.xindexes["x"].equals(da.xindexes["x"])


def test_sel_containing_cell():
    """Selecting by x/y without a method gives the cell containing the
    point, not the nearest centre, on package arrays, after isel, and on
    a StructuredGrid's dataset; points outside the grid raise."""
    from flopy.discretization import StructuredGrid as LegacyStructuredGrid

    from flopy4.mf6.utils.grid import CellIndex, StructuredGrid

    kwargs = dict(nlay=1, nrow=2, ncol=3, delr=[1.0, 1.0, 4.0], delc=[2.0, 1.0])
    gwf = Gwf(dis=Dis(xorigin=10.0, botm=[0.0], idomain=np.arange(6).reshape(1, 2, 3), **kwargs))
    da = gwf.dis.to_dataarray("idomain").isel(layer=0)
    assert isinstance(da.xindexes["x"], CellIndex)
    assert da.sel(x=12.2, y=2.5).item() == 2
    assert da.sel(x=12.2, y=2.5, method="nearest").item() == 1
    # on an edge, the lower row or column (west or north), as in flopy3
    assert da.sel(x=12.0, y=1.0).item() == 1
    assert da.sel(x=12.0 - 1e-12, y=1.0 - 1e-12).item() == 1
    assert da.sel(x=12.0 + 1e-12, y=1.0 + 1e-12).item() == 1
    legacy = LegacyStructuredGrid(delr=np.array(kwargs["delr"]), delc=np.array(kwargs["delc"]))
    assert legacy.intersect(2.0, 1.0) == (0, 1)
    assert da.sel(x=xr.DataArray([10.0, 16.0], dims="p"), y=0.5).values.tolist() == [3, 5]
    with pytest.raises(KeyError):
        da.sel(x=16.5, y=0.5)
    with pytest.raises(KeyError):
        da.sel(x=12.0, y=3.5)

    sub = da.isel(col=slice(1, 3))
    assert sub.sel(x=15.0, y=0.5).item() == 5
    with pytest.raises(KeyError):
        sub.sel(x=10.5, y=0.5)

    ds = StructuredGrid(xoff=10.0, top=1.0, botm=[0.0], **kwargs).dataset
    assert ds.delr.sel(x=12.2).item() == 4.0


def test_sel_containing_cell_after_align_and_concat():
    """Cell edges survive aligning arrays on overlapping grids (inner and
    outer) and concatenating along col, so sel still gives the containing
    cell; grids that disagree about a cell's edges can't be aligned."""
    from flopy4.mf6.utils.grid import index_xy

    kwargs = dict(nlay=1, nrow=1, ncol=3, delr=[1.0, 1.0, 4.0], delc=[1.0], botm=[0.0])
    da = Gwf(dis=Dis(idomain=np.arange(3).reshape(1, 1, 3), **kwargs)).dis.to_dataarray("idomain")
    da = da.isel(layer=0, row=0)
    left, right = da.isel(col=slice(0, 2)), da.isel(col=slice(1, 3))

    inner = (left + right).x
    assert inner.sel(x=1.9).item() == 1.5
    outer = xr.align(left, right, join="outer")[0]
    assert outer.sel(x=5.5).isnull().item()  # in the wide cell, filled
    assert outer.xindexes["x"].equals(da.xindexes["x"])

    # concat along col, in either order
    assert xr.concat([left.isel(col=[0]), right], "col").xindexes["x"].equals(da.xindexes["x"])
    flipped = xr.concat([right, left.isel(col=[0])], "col")
    assert flipped.sel(x=5.5).item() == 2
    assert flipped.sel(x=0.2).item() == 0

    # same centre, different edges
    narrow = left.isel(col=[0]).drop_indexes("x").assign_coords(dx=0.5)
    with pytest.raises(ValueError, match="edges"):
        xr.align(da, index_xy(narrow), join="outer")


def test_sel_by_elevation():
    """Arrays on a grid's layers get their cells' elevations from the
    discretization's top/botm, as do StructuredGrid's and VertexGrid's
    datasets, and the grid accessor selects by them: a horizontal slice,
    a cell at a world point, or a mask on an elevation range."""
    kwargs = dict(nlay=2, nrow=1, ncol=2, delr=1.0, delc=1.0, xorigin=10.0, angrot=30.0)
    top = np.array([10.0, 6.0])
    botm = np.array([[5.0, 3.0], [0.0, 0.0]])
    dis = Dis(top=top, botm=botm.ravel(), idomain=np.arange(4), **kwargs)
    da = Gwf(dis=dis).dis.to_dataarray("idomain")
    assert da.z_top.dims == ("layer", "row", "col")
    assert da.z_top.values[:, 0].tolist() == [[10.0, 6.0], [5.0, 3.0]]
    assert da.z_bot.values[:, 0].tolist() == botm.tolist()
    assert da.z.values[:, 0].tolist() == [[7.5, 4.5], [2.5, 1.5]]
    # top is the top layer's cells' tops, so it gets layer 0's elevations
    tda = Gwf(dis=dis).dis.to_dataarray("top")
    assert tda.z_top.dims == ("layer", "row", "col")
    assert tda.z_top.values[:, 0].tolist() == [[10.0, 6.0]]
    assert tda.z_bot.values[:, 0].tolist() == [[5.0, 3.0]]
    assert tda.z_top.attrs["long_name"] == "cell top elevation"

    # z=4 is in layer 1 of column 0 and layer 0 of column 1
    out = da.grid.sel_z(4.0)
    assert out.values.tolist() == [[2, 1]]
    assert out.layer.values.tolist() == [[1, 0]]
    assert da.grid.mask_z(4.0, 8.0).values[:, 0].tolist() == [[True, True], [True, False]]

    xw, yw = float(da.x_world[0, 1]), float(da.y_world[0, 1])
    assert da.grid.sel_world(xw, yw, 2.0).item() == 3
    assert da.grid.sel_world(xw, yw, 3.0).item() == 1  # on the interface: upper
    with pytest.raises(KeyError):
        da.grid.sel_world(xw, yw, 6.5)
    xs, ys = (xr.DataArray(c.values[0], dims="point") for c in (da.x_world, da.y_world))
    out = da.grid.sel_world(xs, ys, xr.DataArray([8.0, 1.0], dims="point"))
    assert out.values.tolist() == [0, 3]

    # sel takes z with any other indexers, x/y in the grid's own frame
    assert da.grid.sel(x=1.5, y=0.5, z=2.0).item() == 3
    assert da.grid.sel({"x": 1.4, "y": 0.5}, method="nearest", z=2.0).item() == 3
    assert da.grid.sel(z=4.0).identical(da.grid.sel_z(4.0))
    assert da.grid.sel(col=1, z=4.0).item() == 1
    assert da.grid.sel(x=0.5, y=0.5).identical(da.sel(x=0.5, y=0.5))
    with pytest.raises(KeyError):
        da.grid.sel(z=7.0)  # above column 1's top

    grid = StructuredGrid.from_dis(dis)
    for name in ("z", "z_top", "z_bot"):
        np.testing.assert_array_equal(grid.dataset[name], da[name])
    np.testing.assert_array_equal(grid.botm.z_top, da.z_top)
    assert grid.top.z_top.dims == ("row", "col")
    assert grid.top.z.attrs["long_name"] == "cell centre elevation"
    np.testing.assert_array_equal(grid.top.z_bot, da.z_bot[0])

    vertices = [
        [i, x, y] for i, (x, y) in enumerate([(0, 0), (0, 1), (1, 1), (1, 0), (2, 1), (2, 0)])
    ]
    cell2d = [[0, 0.5, 0.5, 4, 0, 1, 2, 3], [1, 1.5, 0.5, 4, 3, 2, 4, 5]]
    vgrid = VertexGrid(nlay=2, ncpl=2, top=top, botm=botm, vertices=vertices, cell2d=cell2d)
    assert vgrid.dataset.z_top.dims == ("layer", "cell")
    assert vgrid.dataset.z_top.values.tolist() == [[10.0, 6.0], [5.0, 3.0]]
    assert vgrid.dataset.grid.sel_z(4.0).layer.values.tolist() == [1, 0]
    assert vgrid.top.z_bot.values.tolist() == [5.0, 3.0]


def test_to_dataarray_cell_centers_vertex_rotated():
    """A rotated DISV grid's cell centres are rotated counter-clockwise by
    angrot degrees about its origin, as in MF6."""
    gwf = Gwf(
        dis=Disv(
            nlay=1,
            ncpl=2,
            nvert=6,
            xorigin=10.0,
            angrot=90.0,
            top=1.0,
            botm=[0.0],
            vertices=[
                Disv.Vertices(iv=i, xv=x, yv=y)
                for i, (x, y) in enumerate([(0, 0), (0, 1), (1, 1), (1, 0), (2, 1), (2, 0)])
            ],
            cell2d=[
                Disv.Cell2d(icell2d=0, xc=0.5, yc=0.5, icvert=(0, 1, 2, 3, 0)),
                Disv.Cell2d(icell2d=1, xc=1.5, yc=0.5, icvert=(3, 2, 4, 5, 3)),
            ],
        )
    )
    da = gwf.dis.to_dataarray("botm")
    assert da.x.dims == ("cell",)
    assert np.allclose(da.x, [9.5, 9.5])
    assert np.allclose(da.y, [0.5, 1.5])


def test_structured_grid_rotated():
    """A rotated StructuredGrid's x and y are in its own frame, zero at the
    lower-left corner, as to_xarray() writes them, with the rotation in
    its projection coordinate; the same as output (get_coords)."""
    from flopy4.adapters import StructuredGridWrapper
    from flopy4.mf6.utils.grid import get_coords

    kwargs = dict(nlay=1, nrow=2, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=[0.0])
    grid = StructuredGrid(xoff=10.0, yoff=20.0, angrot=90.0, **kwargs)
    assert grid.dataset.x.dims == ("col",)
    assert np.allclose(grid.dataset.x, [0.5, 1.5])
    assert np.allclose(grid.dataset.y, [1.5, 0.5])
    assert grid.dataset.top.attrs["grid_mapping"] == "projection"
    attrs = {"xorigin": 10.0, "yorigin": 20.0, "angrot": 90.0}
    assert grid.dataset.projection.attrs == attrs
    assert np.allclose(grid.dataset.x_world, [[8.5, 8.5], [9.5, 9.5]])
    assert np.allclose(grid.dataset.y_world, [[20.5, 21.5], [20.5, 21.5]])

    wrapper = StructuredGridWrapper(
        nlay=1, nrow=2, ncol=2, delr=np.ones(2), delc=np.ones(2), xoff=10.0, yoff=20.0, angrot=90.0
    )
    coords = get_coords(wrapper)
    assert np.allclose(coords["x"][1], grid.dataset.x)
    assert np.allclose(coords["y"][1], grid.dataset.y)
    assert coords["projection"][2] == attrs


def test_to_dataarray_standalone_has_no_cell_centers():
    """Without a discretization there's no geometry, so no x/y."""
    npf = Npf(dims={"nlay": 1, "nrow": 2, "ncol": 2, "nodes": 4}, k=1.0)
    assert "x" not in npf.to_dataarray("k").coords


def test_to_xarray_standalone_structured():
    """Npf.to_xarray() on a standalone package returns Dataset with all griddata fields."""
    dims = {"nlay": 1, "nrow": 2, "ncol": 2, "nodes": 4}
    npf = Npf(dims=dims, k=2.0, k33=0.2)
    ds = npf.to_xarray()
    assert isinstance(ds, xr.Dataset)
    assert "k" in ds
    assert "k33" in ds
    assert ds.k.dims == ("layer", "row", "col")
    assert ds.k.shape == (1, 2, 2)
    assert np.allclose(ds.k.values, 2.0)


def test_to_dataarray_lazy_dask():
    """to_dataarray() preserves dask laziness — does not trigger compute."""
    da_mod = pytest.importorskip("dask.array")
    dims = {"nlay": 1, "nrow": 2, "ncol": 2, "nodes": 4}
    npf = Npf(dims=dims, k=3.0)
    # Replace eager array with a dask array
    k_dask = da_mod.from_array(npf.k.reshape(1, 4), chunks=(1, 4)).reshape(-1)
    npf.k = k_dask
    da = npf.to_dataarray("k")
    assert isinstance(da.data, da_mod.Array), "to_dataarray must preserve dask Array"
    assert da.dims == ("layer", "row", "col")


def test_npf_to_xarray_via_parent_chain():
    """Npf.to_xarray() resolves dims via the parent model's dis.get_dims().

    Packages call resolve_dims(), which traverses gwf -> dis.get_dims() to
    learn nlay/nrow/ncol without needing a grid object to be passed
    explicitly.
    """
    dims = {"nlay": 1, "nrow": 2, "ncol": 2, "nodes": 4}
    dis = Dis(dims=dims, nlay=1, nrow=2, ncol=2, delr=1.0, delc=1.0, top=0.0, botm=-1.0)
    npf = Npf(dims=dims, k=2.5)
    ic = Ic(dims=dims, strt=10.0)
    gwf = Gwf(dis=dis, npf=npf, ic=ic, dims=dims)

    # NPF and IC both resolve dims via parent chain (gwf → dis)
    npf_ds = gwf.npf.to_xarray()
    assert isinstance(npf_ds, xr.Dataset)
    assert "k" in npf_ds, f"Expected 'k' in npf dataset, got: {list(npf_ds.data_vars)}"
    assert npf_ds.k.dims == ("layer", "row", "col")
    assert npf_ds.k.shape == (1, 2, 2)
    assert np.allclose(npf_ds.k.values, 2.5)

    ic_ds = gwf.ic.to_xarray()
    assert isinstance(ic_ds, xr.Dataset)
    assert "strt" in ic_ds
    assert ic_ds.strt.shape == (1, 2, 2)
    assert np.allclose(ic_ds.strt.values, 10.0)


def test_to_xarray_constants_attached_later():
    """Constants given before the package knows its grid (NPF's default
    icelltype, IC's strt) are still scalars when attached; to_xarray()
    fills them to the grid instead of failing to reshape them."""
    dims = {"nlay": 1, "nrow": 2, "ncol": 3, "nodes": 6}
    dis = Dis(dims=dims, nlay=1, nrow=2, ncol=3, delr=1.0, delc=1.0, top=0.0, botm=-1.0)
    gwf = Gwf(dis=dis, dims=dims)
    gwf.npf = Npf(k=np.ones(6))
    gwf.ic = Ic(strt=10.0)

    npf_ds = gwf.npf.to_xarray()
    assert npf_ds.icelltype.dims == ("layer", "row", "col")
    assert (npf_ds.icelltype.values == 0).all()
    ic_ds = gwf.ic.to_xarray()
    assert ic_ds.strt.shape == (1, 2, 3)
    assert np.allclose(ic_ds.strt.values, 10.0)


def test_dis_to_xarray_axis_arrays():
    """DIS's delr/delc lie along one axis each, not on the cells."""
    dims = {"nlay": 1, "nrow": 2, "ncol": 3, "nodes": 6}
    dis = Dis(dims=dims, nlay=1, nrow=2, ncol=3, delr=[1.0, 2.0, 3.0], delc=1.0, top=0.0, botm=-1.0)
    ds = dis.to_xarray()
    assert ds.delr.dims == ("col",)
    assert ds.delr.values.tolist() == [1.0, 2.0, 3.0]
    assert ds.delc.dims == ("row",)
    assert ds.botm.dims == ("layer", "row", "col")


def test_to_xarray_filled_constant_matches_given_array():
    """A constant filled on the way out has the field's dtype, and is as
    writable as one filled when the package knew its grid."""
    dims = {"nlay": 2, "nrow": 2, "ncol": 3, "nodes": 12}
    dis = Dis(dims=dims, nlay=2, nrow=2, ncol=3, delr=1.0, delc=1.0, top=0.0, botm=[-1.0, -2.0])
    gwf = Gwf(dis=dis, dims=dims)
    gwf.ic = Ic(strt=10)  # an int, on a double field

    filled = gwf.ic.to_dataarray("strt")
    known = Ic(strt=10, dims=dims).to_dataarray("strt")
    assert filled.dims == known.dims == ("layer", "row", "col")
    assert filled.shape == (2, 2, 3)
    assert filled.dtype == known.dtype == np.float64
    assert filled.values.flags.writeable


def test_to_dataarray_constant_without_grid():
    """With no grid to fill, a constant stays a scalar."""
    da = Ic(strt=10.0).to_dataarray("strt")
    assert da.dims == ()
    assert da.item() == 10.0


def test_to_dataarray_constant_on_disv():
    dis = Disv(nlay=2, ncpl=4, nvert=6, top=0.0, botm=[-1.0, -2.0])
    gwf = Gwf(dis=dis)
    gwf.ic = Ic(strt=10.0)
    da = gwf.ic.to_dataarray("strt")
    assert da.dims == ("layer", "cell")
    assert da.shape == (2, 4)


def test_to_dataarray_period_arrays_on_cells():
    """Period arrays stay on the cells beside DIS's axis arrays, one layer's
    worth for RCHA's recharge, whether a period is one value or a full one."""
    from flopy4.mf6.gwf import Rcha

    dis = Dis(nlay=2, nrow=2, ncol=3, delr=[1.0, 2.0, 3.0], delc=1.0, top=0.0, botm=[-1.0, -2.0])
    gwf = Gwf(dis=dis)
    gwf.rch = [Rcha(recharge={0: 0.1, 2: np.full(6, 0.3)})]

    da = gwf.rch[0].to_dataarray("recharge")
    assert da.dims == ("kper", "layer", "row", "col")
    assert da.shape == (3, 1, 2, 3)
    # period 1 fills forward from period 0, a constant filled to the grid
    assert da.values[:, 0, 0, 0].tolist() == [0.1, 0.1, 0.3]
    assert gwf.dis.to_dataarray("delr").dims == ("col",)


def test_dis2d_to_dataarray_axis_arrays():
    from flopy4.mf6.olf import Dis2d

    dis = Dis2d(nrow=2, ncol=3, delr=[1.0, 2.0, 3.0], delc=1.0, bottom=0.0)
    assert dis.to_dataarray("delr").dims == ("col",)
    assert dis.to_dataarray("delc").dims == ("row",)


def test_to_dataarray_axis_array_stays_lazy():
    da = pytest.importorskip("dask.array")
    dims = {"nlay": 1, "nrow": 2, "ncol": 3, "nodes": 6}
    dis = Dis(dims=dims, nlay=1, nrow=2, ncol=3, delr=da.ones(3), delc=1.0, top=0.0, botm=-1.0)
    assert isinstance(dis.to_dataarray("delr").data, da.Array)


# ---------------------------------------------------------------------------
# Dis/Disv class identity across models
# ---------------------------------------------------------------------------


def test_dis_class_identity():
    """Each model's Dis is a distinct class, not a re-export of gwf.Dis."""
    from flopy4.mf6 import gwe, gwf, gwt, prt

    assert gwt.Dis is not gwf.Dis
    assert gwe.Dis is not gwf.Dis
    assert prt.Dis is not gwf.Dis
    assert gwt.Dis.__module__ == "flopy4.mf6.gwt.dis"
    assert gwe.Dis.__module__ == "flopy4.mf6.gwe.dis"
    assert prt.Dis.__module__ == "flopy4.mf6.prt.dis"


def test_disv_class_identity():
    """Each model's Disv is a distinct class, not a re-export of gwf.Disv."""
    from flopy4.mf6 import gwe, gwf, gwt, prt

    assert gwt.Disv is not gwf.Disv
    assert gwe.Disv is not gwf.Disv
    assert prt.Disv is not gwf.Disv
    assert gwt.Disv.__module__ == "flopy4.mf6.gwt.disv"
    assert gwe.Disv.__module__ == "flopy4.mf6.gwe.disv"
    assert prt.Disv.__module__ == "flopy4.mf6.prt.disv"


def test_gwt_gwe_disv_instantiate():
    """gwt.Disv and gwe.Disv can be instantiated with basic grid dims."""
    from flopy4.mf6 import gwe, gwt

    for cls in (gwt.Disv, gwe.Disv):
        d = cls(nlay=1, ncpl=4)
        assert d.nlay == 1
        assert d.ncpl == 4
        assert hasattr(d, "ncf")


# ---------------------------------------------------------------------------
# grid coercion and grid property for gwt, gwe, prt
# ---------------------------------------------------------------------------


def test_gwt_coerce_grid_structured():
    from flopy4.mf6.gwt import Dis as GwtDis
    from flopy4.mf6.gwt import Gwt

    grid = StructuredGrid.uniform(nlay=1, nrow=5, ncol=5)
    gwt = Gwt(dis=grid)
    assert isinstance(gwt.dis, GwtDis)
    assert gwt.dis.nrow == 5
    assert isinstance(gwt.grid, StructuredGrid)


def test_gwt_coerce_grid_vertex(vgrid):
    from flopy4.mf6.gwt import Disv as GwtDisv
    from flopy4.mf6.gwt import Gwt

    grid = VertexGrid(
        nlay=vgrid["nlay"],
        ncpl=vgrid["ncpl"],
        vertices=vgrid["vertices"],
        cell2d=vgrid["cell2d"],
    )
    gwt = Gwt(dis=grid)
    assert isinstance(gwt.dis, GwtDisv)
    assert gwt.dis.ncpl == vgrid["ncpl"]
    assert isinstance(gwt.grid, VertexGrid)


def test_gwe_coerce_grid_structured():
    from flopy4.mf6.gwe import Dis as GweDis
    from flopy4.mf6.gwe import Gwe

    grid = StructuredGrid.uniform(nlay=1, nrow=5, ncol=5)
    gwe = Gwe(dis=grid)
    assert isinstance(gwe.dis, GweDis)
    assert gwe.dis.nrow == 5
    assert isinstance(gwe.grid, StructuredGrid)


def test_gwe_coerce_grid_vertex(vgrid):
    from flopy4.mf6.gwe import Disv as GweDisv
    from flopy4.mf6.gwe import Gwe

    grid = VertexGrid(
        nlay=vgrid["nlay"],
        ncpl=vgrid["ncpl"],
        vertices=vgrid["vertices"],
        cell2d=vgrid["cell2d"],
    )
    gwe = Gwe(dis=grid)
    assert isinstance(gwe.dis, GweDisv)
    assert gwe.dis.ncpl == vgrid["ncpl"]
    assert isinstance(gwe.grid, VertexGrid)


def test_prt_coerce_grid_structured():
    from flopy4.mf6.prt import Dis as PrtDis
    from flopy4.mf6.prt import Prt

    grid = StructuredGrid.uniform(nlay=1, nrow=5, ncol=5)
    prt = Prt(dis=grid)
    assert isinstance(prt.dis, PrtDis)
    assert prt.dis.nrow == 5
    assert isinstance(prt.grid, StructuredGrid)


def test_prt_coerce_grid_vertex(vgrid):
    from flopy4.mf6.prt import Disv as PrtDisv
    from flopy4.mf6.prt import Prt

    grid = VertexGrid(
        nlay=vgrid["nlay"],
        ncpl=vgrid["ncpl"],
        vertices=vgrid["vertices"],
        cell2d=vgrid["cell2d"],
    )
    prt = Prt(dis=grid)
    assert isinstance(prt.dis, PrtDisv)
    assert prt.dis.ncpl == vgrid["ncpl"]
    assert isinstance(prt.grid, VertexGrid)


def test_explicit_parent_top_down():
    """Component._parent, populated for top-down construction (a child
    passed as a constructor kwarg) by the parent's own
    _set_child_parents()."""
    dis = Dis(nlay=2, nrow=3, ncol=3)
    gwf = Gwf(dis=dis)
    assert dis._parent is gwf
    assert gwf._parent is None


def test_explicit_parent_bottom_up_non_package():
    """The bottom-up (`parent=`) half of _parent tracking works for a
    non-Package component (Model/WorkspaceComponent/Component's own chain), whose
    own __attrs_post_init__ chains to Component's."""
    sim = Simulation()
    gwf = Gwf(parent=sim, name="gwf")
    assert gwf._parent is sim


def test_explicit_parent_bottom_up_package():
    """The bottom-up (`parent=`) half of `_parent` tracking also works
    for a Package subclass, which requires Package.__attrs_post_init__
    to chain to Component.__attrs_post_init__ via super() -- see that
    method's own docstring for why the chaining order matters.
    """
    gwf = Gwf()
    ic = Ic(parent=gwf)
    assert ic.parent is gwf  # the `parent` property just reads `_parent`
    assert ic._parent is gwf
    assert gwf.ic is ic  # attached into the migrated field too


def test_parent_setter_reattach():
    """Assigning `.parent` after construction moves the component to a
    new parent: detaches from the old parent's field, attaches into the
    matching field on the new one, and updates `_parent` on both ends.
    """
    gwf1 = Gwf()
    gwf2 = Gwf()
    ic = Ic(parent=gwf1)
    assert gwf1.ic is ic

    ic.parent = gwf2
    assert ic.parent is gwf2
    assert ic._parent is gwf2
    assert gwf2.ic is ic
    assert gwf1.ic is None


def test_parent_setter_detach():
    """Assigning `.parent = None` detaches a component from its parent
    entirely, clearing the field that held it."""
    gwf = Gwf()
    ic = Ic(parent=gwf)
    assert gwf.ic is ic

    ic.parent = None
    assert ic.parent is None
    assert ic._parent is None
    assert gwf.ic is None


def test_layered_int_griddata_keeps_int_dtype():
    dis = Dis(nlay=2, nrow=1, ncol=3, top=1.0, botm=[0.0, -1.0], idomain=1)
    assert dis.idomain.dtype == np.int64


def test_filename_is_path():
    """`filename` accepts a str or Path, is stored as a Path, and goes into
    the name file with POSIX separators."""
    from pathlib import PureWindowsPath

    from flopy4.mf6.codec.writer.filters import quote_if_needed
    from flopy4.mf6.converter.binding import write_row

    ic = Ic(filename="gwf.ic")
    assert ic.filename == Path("gwf.ic")
    ic.filename = "other.ic"
    assert ic.filename == Path("other.ic")
    ic.filename = Path("sub") / "gwf.ic"
    assert write_row(ic, ("ftype", "filename")) == ("IC6", "sub/gwf.ic")
    assert quote_if_needed(PureWindowsPath("sub\\gwf.ic")) == "sub/gwf.ic"


def test_external_array_path_is_posix():
    """An external array's OPEN/CLOSE path is written with POSIX separators."""
    from pathlib import PureWindowsPath

    from flopy4.mf6.codec.writer import _JINJA_ENV

    macros = _JINJA_ENV.get_template("macros.jinja").module
    value = xr.DataArray(np.ones(3), attrs={"open_close": PureWindowsPath("data\\top.dat")})
    out = str(macros.array("top", value, how="external"))  # type: ignore[attr-defined]
    assert "OPEN/CLOSE data/top.dat" in out


def _dis(**kwargs):
    kw = dict(nlay=2, nrow=1, ncol=3, top=1.0, botm=[0.0, -1.0], idomain=1)
    kw.update(kwargs)
    return Dis(**kw)


def test_eq_arrays():
    assert _dis() == _dis()
    assert _dis() != _dis(top=2.0)
    idomain = np.ones(6, dtype=np.int64)
    idomain[3] = 0
    assert _dis(idomain=idomain) != _dis()
    assert _dis(idomain=idomain) == _dis(idomain=idomain.copy())


def test_eq_array_dtype_and_shape_matter():
    from flopy4.mf6._types import array_eq

    assert not array_eq(np.ones(3, dtype=np.int64), np.ones(3, dtype=np.float64))
    assert not array_eq(np.ones(3), np.ones(4))
    assert not array_eq(np.ones((1, 3)), np.ones(3))


def test_eq_row_array_ints_and_floats():
    """A row's array is a tuple, of ints or floats as given or read: they
    compare by value."""
    from flopy4.mf6._types import array_eq

    assert array_eq((1, 2), (1.0, 2.0))
    assert not array_eq((1, 2), (1.0, 2.5))
    assert array_eq(((0, 1), (0, 2)), ((0, 1), (0, 2)))
    assert not array_eq((1, 2), (1, 2, 3))


def test_eq_array_nan_equal():
    from flopy4.mf6._types import array_eq

    a = np.array([1.0, np.nan])
    assert array_eq(a, a.copy())
    assert not array_eq(a, np.array([np.nan, 1.0]))
    assert array_eq(np.array(["a", "b"], dtype=object), np.array(["a", "b"], dtype=object))


def test_eq_ignores_parent_and_dims():
    assert Ims(dims={"nodes": 3}) == Ims(dims={"nodes": 4})
    assert Ims(parent=Simulation()) == Ims(name="ims-1")
    assert Ims(inner_maximum=10) != Ims(inner_maximum=20)


def test_dims_none_is_empty():
    ic = Ic(dims=None)
    assert ic.dims == {}
    assert Ic(dims={"nodes": 4}).strt.shape == (4,)


def test_eq_on_subclass_with_own_decorator():
    import attrs

    @attrs.define(kw_only=True, slots=False)
    class MyDis(Dis):
        extra: int = attrs.field(default=0)

    a = MyDis(nlay=1, nrow=1, ncol=2, top=1.0, botm=[0.0], idomain=1)
    b = MyDis(nlay=1, nrow=1, ncol=2, top=1.0, botm=[0.0], idomain=1)
    assert a == b
    assert a != MyDis(nlay=1, nrow=1, ncol=2, top=1.0, botm=[0.0], idomain=1, extra=1)


def test_eq_dask_arrays_are_not_computed():
    da = pytest.importorskip("dask.array")
    from flopy4.mf6._types import array_eq

    def boom(x):
        raise AssertionError("computed")

    lazy = da.ones(4, chunks=2).map_blocks(boom, dtype=float)
    assert array_eq(lazy, lazy)
    assert not array_eq(lazy, da.ones(4, chunks=2).map_blocks(boom, dtype=float, name="other"))
    assert not array_eq(lazy, np.ones(4))
    same = da.from_array(np.arange(4.0), chunks=2, name="x")
    assert array_eq(same, da.from_array(np.arange(4.0), chunks=2, name="x"))
    assert not array_eq(same, same.rechunk(4))


def test_eq_disv():
    def make(xv):
        return Disv(
            nlay=1,
            ncpl=1,
            nvert=3,
            top=1.0,
            botm=[0.0],
            idomain=1,
            vertices=[(0, 0.0, 0.0), (1, xv, 0.0), (2, 0.0, 1.0)],
            cell2d=[Disv.Cell2d(icell2d=0, xc=0.3, yc=0.3, icvert=(0, 1, 2))],
        )

    assert make(1.0) == make(1.0)
    assert make(1.0) != make(2.0)


def test_eq_model_with_children():
    def make(k):
        return Gwf(
            dis=Dis(nlay=2, nrow=1, ncol=3, top=1.0, botm=[0.0, -1.0], idomain=1),
            npf=Npf(k=k),
            ic=Ic(strt=1.0),
        )

    assert make(2.0) == make(2.0)
    assert make(2.0) != make(3.0)


def test_eq_simulation():
    def make(head):
        gwf = Gwf(
            dis=Dis(nlay=1, nrow=1, ncol=3, top=1.0, botm=[0.0], idomain=1),
            npf=Npf(k=2.0),
            ic=Ic(strt=1.0),
            chd=[Chd(stress_period_data={0: [[(0, 0, 0), head]]})],
        )
        return Simulation(tdis=Tdis(nper=1), models=[gwf], solutiongroup=[Ims(name="ims")])

    assert make(1.0) == make(1.0)
    assert make(1.0) != make(2.0)


def test_eq_aux_names():
    from flopy4.mf6.gwf import Wel

    assert Wel(auxiliary=["a", "b"]) == Wel(auxiliary=["a", "b"])
    assert Wel(auxiliary=["a", "b"]) != Wel(auxiliary=["a", "c"])


def test_all_array_fields_have_array_eq():
    """Every array-typed field must compare with array_eq: attrs' default
    elementwise == is not a valid __eq__ result."""
    import importlib
    import pkgutil

    import attrs

    import flopy4.mf6 as mf6
    from flopy4.mf6.component import Component

    for info in pkgutil.walk_packages(mf6.__path__, "flopy4.mf6."):
        if ".utils" not in info.name and ".codec" not in info.name:
            importlib.import_module(info.name)

    def subclasses(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from subclasses(sub)

    bad = [
        f"{cls.__module__}.{cls.__name__}.{f.name}"
        for cls in set(subclasses(Component))
        if attrs.has(cls)
        for f in attrs.fields(cls)
        if f.eq
        and f.eq_key is None
        and any(s in repr(f.type) for s in ("ArrayLike", "ndarray", "NDArray"))
    ]
    assert not bad, sorted(bad)


def test_child_coerce_time():
    sim = Simulation(tdis=Time(perlen=[1.0, 2.0], nstp=[1, 1], tsmult=[1.0, 1.0]))
    assert isinstance(sim.tdis, Tdis)
    assert sim.tdis.nper == 2


def test_child_coerce_wrong_type():
    with pytest.raises(TypeError, match="Tdis"):
        Simulation(tdis="nope")
    with pytest.raises(TypeError, match="Dis or Disu or Disv"):
        Gwf(dis=42)
    with pytest.raises(TypeError, match="Chd or Chdg"):
        Gwf(chd=[42])


def test_disv_round_trip_equality(function_tmpdir):
    from flopy4.mf6.codec import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    disv = Disv(
        nlay=1,
        ncpl=1,
        nvert=3,
        top=1.0,
        botm=[0.0],
        idomain=1,
        vertices=[(0, 0.0, 0.0), (1, 1.0, 0.0), (2, 0.0, 1.0)],
        cell2d=[Disv.Cell2d(icell2d=0, xc=0.3, yc=0.3, icvert=(0, 1, 2))],
    )
    path = function_tmpdir / "x.disv"
    path.write_text(dumps(unstructure_component(disv)))
    loaded = Disv.load(path)
    assert loaded.cell2d[0].ncvert == 3
    assert loaded == disv


def test_count_column_filled_and_checked():
    cell = Disv.Cell2d(icell2d=0, xc=0.0, yc=0.0, icvert=(0, 1, 2))
    assert cell.ncvert == 3
    with pytest.raises(ValueError, match="ncvert"):
        Disv.Cell2d(icell2d=0, xc=0.0, yc=0.0, ncvert=4, icvert=(0, 1, 2))


def test_count_column_follows_array_reassignment():
    from flopy4.mf6.codec import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    cell = Disv.Cell2d(icell2d=0, xc=0.0, yc=0.0, icvert=(0, 1, 2))
    cell.icvert = (0, 1, 2, 3)
    assert cell.ncvert == 4
    disv = Disv(
        nlay=1,
        ncpl=1,
        nvert=4,
        top=1.0,
        botm=[0.0],
        idomain=1,
        vertices=[(0, 0.0, 0.0), (1, 1.0, 0.0), (2, 1.0, 1.0), (3, 0.0, 1.0)],
        cell2d=[cell],
    )
    assert "1 0.0 0.0 4 1 2 3 4" in dumps(unstructure_component(disv))


def test_disv_array_inputs_and_views():
    iv = np.arange(3)
    xv = np.array([0.0, 1.0, 0.0])
    yv = np.array([0.0, 0.0, 1.0])
    records = [Disv.Cell2dRecord(0, 0.3, 0.3, 3, (0, 1, 2))]
    dis = Disv(
        nlay=1,
        ncpl=1,
        nvert=3,
        top=1.0,
        botm=[0.0],
        idomain=1,
        iv=iv,
        xv=xv,
        yv=yv,
        cell2ddata=records,
    )
    assert Disv.Cell2dRecord is Disv.Cell2d
    np.testing.assert_array_equal(dis.iv, iv)
    np.testing.assert_array_equal(dis.xv, xv)
    np.testing.assert_array_equal(dis.yv, yv)
    assert dis.cell2ddata is dis.cell2d
    assert dis.cell2d[0].icvert == (0, 1, 2)
    same = Disv(
        nlay=1,
        ncpl=1,
        nvert=3,
        top=1.0,
        botm=[0.0],
        idomain=1,
        vertices=list(zip(iv, xv, yv)),
        cell2d=records,
    )
    assert dis == same
    assert Disv(nlay=1, ncpl=1).iv is None


def test_disv_array_inputs_conflict():
    with pytest.raises(ValueError, match="both"):
        Disv(vertices=[(0, 0.0, 0.0)], xv=[0.0], yv=[0.0])
    with pytest.raises(ValueError, match="both"):
        Disv(cell2d=[], cell2ddata=[])
    with pytest.raises(ValueError, match="xv and yv"):
        Disv(xv=[0.0])


# ---------------------------------------------------------------------------
# generated model classes
# ---------------------------------------------------------------------------


def _gwt_sim(workspace, **packages):
    from flopy4.mf6.gwt import Dis as GwtDis
    from flopy4.mf6.gwt import Gwt

    gwt = Gwt(name="gwt", dis=GwtDis(nlay=1, nrow=1, ncol=3, top=1.0, botm=[0.0]), **packages)
    return Simulation(
        name="sim",
        workspace=workspace,
        tdis=Tdis(nper=1),
        models=[gwt],
        solutiongroup=[Ims(name="ims")],
    )


def test_gwt_fmi_ist_api_round_trip(function_tmpdir):
    """GWT's FMI, IST and API come from its name file, IST and API as lists."""
    from flopy4.mf6.gwt import Api, Fmi, Ist

    fmi = Fmi(
        flow_imbalance_correction=True,
        packagedata=[Fmi.Packagedata(flowtype="GWFHEAD", fname=Path("gwf.hds"))],
    )
    packages = [Ist(porosity=0.1 * i, volfrac=0.2, zetaim=0.3) for i in (1, 2)]
    sim = _gwt_sim(function_tmpdir, fmi=fmi, ist=packages, api=[Api(), Api()])
    sim.write()

    text = (function_tmpdir / "gwt.nam").read_text()
    assert "FMI6" in text
    assert text.count("IST6") == 2
    assert text.count("API6") == 2

    gwt = Simulation.load(function_tmpdir / "mfsim.nam")["gwt"]
    assert gwt.fmi.flow_imbalance_correction
    assert [r.flowtype for r in gwt.fmi.packagedata] == ["GWFHEAD"]
    assert [r.fname for r in gwt.fmi.packagedata] == [Path("gwf.hds")]
    assert len(gwt.ist) == 2
    np.testing.assert_allclose(gwt.ist[1].porosity, 0.2)
    assert len(gwt.api) == 2


def test_model_unmatched_package_warns(function_tmpdir):
    """A name-file package no field takes, like one flopy4 has no class
    for yet, warns instead of vanishing."""
    _gwt_sim(function_tmpdir).write()
    nam = function_tmpdir / "gwt.nam"
    nam.write_text(nam.read_text().replace("END PACKAGES", " ZZZ6 gwt.zzz zzz\nEND PACKAGES"))

    with pytest.warns(UserWarning, match="ZZZ6"):
        Simulation.load(function_tmpdir / "mfsim.nam")


def test_dis_to_dataarray_outside_a_model():
    """A discretization sizes its own arrays, without a model to resolve from."""
    dis = Dis(nlay=2, nrow=3, ncol=4, top=5.0, botm=[0.0, -1.0], idomain=1)
    assert dis.to_dataarray("botm").dims == ("layer", "row", "col")
    assert dis.to_dataarray("botm").shape == (2, 3, 4)
    assert dis.to_dataarray("idomain").shape == (2, 3, 4)
    assert dis.to_dataarray("top").shape == (1, 3, 4)


def test_dis_to_dataarray_outside_a_model_matches_inside():
    def dis():
        return Dis(nlay=2, nrow=3, ncol=4, top=5.0, botm=[0.0, -1.0], delr=2.0, delc=3.0)

    inside = dis()
    Gwf(dis=inside)
    outside = dis()
    for name in ("botm", "top", "delr", "delc"):
        xr.testing.assert_identical(outside.to_dataarray(name), inside.to_dataarray(name))


def test_dis_to_xarray_outside_a_model():
    ds = Dis(nlay=1, nrow=3, ncol=4, top=5.0, botm=0.0).to_xarray()
    assert ds["botm"].dims == ("layer", "row", "col")
    assert ds["top"].dims == ("row", "col")


@pytest.mark.parametrize("nlay", [1, 2])
@pytest.mark.parametrize("vertex", [False, True], ids=["dis", "disv"])
def test_discretization_to_xarray(nlay, vertex):
    """A discretization's dataset has top on one layer's cells and its other
    cell arrays on all layers, with the elevations of all layers, as its
    grid's dataset does."""
    top = np.array([5.0, 6.0])
    botm = np.array([[1.0, 2.0], [0.0, -1.0]])[:nlay]
    kwargs = dict(nlay=nlay, top=top, botm=botm.ravel(), idomain=np.ones(2 * nlay, dtype=int))
    if vertex:
        xy = [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)]
        vertices = [(i, float(x), float(y)) for i, (x, y) in enumerate(xy)]
        cell2d = [(0, 0.5, 0.5, (0, 3, 4, 1, 0)), (1, 1.5, 0.5, (1, 4, 5, 2, 1))]
        dis = Disv(ncpl=2, nvert=6, vertices=vertices, cell2d=cell2d, **kwargs)
    else:
        dis = Dis(nrow=1, ncol=2, **kwargs)
    ds, expected = dis.to_xarray(), dis.to_grid().dataset
    for name in ("top", "botm", "idomain", "z", "z_top", "z_bot"):
        assert ds[name].dims == expected[name].dims
        np.testing.assert_array_equal(ds[name], expected[name])


def test_disv_to_dataarray_outside_a_model():
    dis = Disv(nlay=2, ncpl=4, nvert=6, top=0.0, botm=[-1.0, -2.0])
    da = dis.to_dataarray("botm")
    assert da.dims == ("layer", "cell")
    assert da.shape == (2, 4)


def test_to_dataarray_consumer_outside_a_model_stays_unsized():
    """A package that doesn't provide dims still has none without a model."""
    assert Ic(strt=[1.0, 2.0]).to_dataarray("strt").dims == ("node",)


def test_to_xarray_period_arrays_share_periods_without_nper():
    """With no simulation to give nper, a package's fields align on the
    last period any of them gives."""
    from flopy4.mf6.gwf import Rcha

    rch = Rcha(
        recharge={0: np.array([0.1, 0.2]), 1: np.array([0.3, 0.4])},
        irch={0: np.array([0, 1])},
    )
    ds = rch.to_xarray()
    assert ds.sizes["kper"] == 2
    np.testing.assert_array_equal(ds["irch"].isel(kper=0), ds["irch"].isel(kper=1))
    assert rch.period_array("irch").shape[0] == 2
    assert rch.period_array("irch", nper=4).shape[0] == 4


def test_dis_to_dataarray_constant_set_outside_a_model():
    """A constant set after construction is filled from the package's own dims."""
    dis = Dis(nlay=2, nrow=3, ncol=4, top=5.0, botm=[0.0, -1.0])
    dis.top = 7.0
    assert np.ndim(dis.top) == 0
    da = dis.to_dataarray("top")
    assert da.shape == (1, 3, 4)
    assert (da == 7.0).all()


def test_to_dataarray_period_constants_need_a_shape():
    """One value each period has no shape without an array, a model or dims."""
    from flopy4.mf6.gwf import Rcha

    with pytest.raises(ValueError, match="pass its dims"):
        Rcha(recharge={0: 0.1, 1: 0.2}).to_dataarray("recharge")

    rch = Rcha(recharge={0: 0.1, 1: 0.2}, irch={0: 1}, dims={"ncpl": 4})
    ds = rch.to_xarray()
    assert ds["recharge"].dims == ("kper", "layer", "cell")
    assert ds["recharge"].shape == (2, 1, 4)
    assert (ds["recharge"].isel(kper=1) == 0.2).all()


@pytest.mark.parametrize("format", ["json", "toml"])
def test_unsupported_format_raises(function_tmpdir, format):
    """Only the MF6 format is read and written."""
    ic = Ic(strt=1.0, filename="flow.ic")
    with pytest.raises(NotImplementedError, match=f"{format} format isn't supported"):
        ic.write(format=format)
    path = function_tmpdir / "flow.nam"
    path.write_text("{}")
    with pytest.raises(NotImplementedError, match=f"{format} format isn't supported"):
        Gwf.load(path, format=format)
