"""Grid packages as their list packages."""

import numpy as np
import pytest

from flopy4.mf6.constants import FILL_DNODATA
from flopy4.mf6.grid_lists import _Rows, grid_to_list, list_class
from flopy4.mf6.gwf import Chd, Chdg, Dis, Drn, Drng, Ghb, Ghbg, Gwf, Riv, Rivg, Wel, Welg
from flopy4.mf6.lazy_list import LazyTable

SHAPE = (3, 4, 5)
D = FILL_DNODATA


def _gwf(idomain=None, nper=4):
    nlay, nrow, ncol = SHAPE
    dis = Dis(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=1.0,
        delc=1.0,
        top=0.0,
        botm=[-1.0, -2.0, -3.0],
        idomain=np.ones(SHAPE, dtype=int) if idomain is None else idomain,
    )
    return Gwf(name="gwf", dis=dis, dims={"nper": nper})


def _grid(cells: dict, fill=D):
    a = np.full(SHAPE, fill)
    for cell, v in cells.items():
        a[cell] = v
    return a


def _rows(table):
    cols = table[0 : len(table)].columns
    return {tuple(int(x) for x in c): float(v) for c, v in zip(cols["cellid"], cols["stage"])}


@pytest.mark.parametrize(
    "grid, lst", [(Chdg, Chd), (Welg, Wel), (Drng, Drn), (Ghbg, Ghb), (Rivg, Riv)]
)
def test_list_class(grid, lst):
    assert list_class(grid) is lst


def test_list_class_not_grid():
    with pytest.raises(TypeError):
        list_class(Riv)


def test_rows_by_period():
    """A row per boundary cell in each period with a block; a cleared block
    has none; an array a block leaves out keeps its values."""
    gwf = _gwf()
    first = {(0, 0, 0): 1.0, (1, 2, 3): 2.0}
    later = {(0, 0, 0): 3.0, (1, 2, 3): 4.0}
    rivg = Rivg(
        parent=gwf,
        stage={0: _grid(first), 1: _grid(later), 3: None},
        cond={0: _grid(first, 0.0) + 10.0},
        rbot={0: _grid(first) - 1.0, 1: _grid(later) - 1.0},
        save_flows=True,
    )
    riv = grid_to_list(rivg)
    assert isinstance(riv, Riv) and riv.save_flows
    spd = riv.stress_period_data
    assert sorted(spd) == [0, 1, 3]
    assert all(isinstance(t, LazyTable) for t in spd.values())
    assert _rows(spd[0]) == first
    assert _rows(spd[1]) == later
    assert len(spd[3]) == 0
    assert spd[1][0:2].columns["cond"].tolist() == [11.0, 12.0]


def test_inactive_cells_have_no_rows():
    idomain = np.ones(SHAPE, dtype=int)
    idomain[0, 0, 0] = 0
    gwf = _gwf(idomain)
    cells = {(0, 0, 0): 1.0, (1, 1, 1): 2.0}
    rivg = Rivg(parent=gwf, stage={0: _grid(cells)}, cond={0: _grid(cells)}, rbot={0: _grid(cells)})
    assert _rows(grid_to_list(rivg).stress_period_data[0]) == {(1, 1, 1): 2.0}


def test_aux():
    gwf = _gwf()
    cells = {(0, 1, 2): 5.0}
    welg = Welg(
        parent=gwf,
        auxiliary=["a", "b"],
        q={0: _grid(cells)},
        aux={0: {"a": _grid(cells) + 1, "b": _grid(cells) + 2}},
    )
    wel = grid_to_list(welg)
    assert list(wel.auxiliary) == ["a", "b"]
    assert wel.stress_period_data[0][0:1].columns["aux"].tolist() == [[6.0, 7.0]]


@pytest.mark.parametrize("chunk", [1, 7, 60])
def test_dask_equals_numpy(chunk):
    """Rows from dask arrays, in chunks of any size, equal numpy's, read
    whole or a few at a time."""
    da = pytest.importorskip("dask.array")
    rng = np.random.default_rng(1)
    given = [np.where(rng.random(SHAPE) < 0.4, rng.random(SHAPE), D) for _ in range(2)]

    def rivg(gwf, wrap):
        return Rivg(
            parent=gwf,
            stage={k: wrap(a) for k, a in enumerate(given)},
            cond={k: wrap(np.where(a == D, D, 1.0)) for k, a in enumerate(given)},
            rbot={k: wrap(np.where(a == D, D, a - 1)) for k, a in enumerate(given)},
        )

    eager = grid_to_list(rivg(_gwf(), lambda a: a)).stress_period_data
    lazy = grid_to_list(
        rivg(_gwf(), lambda a: da.from_array(a.ravel(), chunks=chunk))
    ).stress_period_data
    for k in eager:
        n = len(eager[k])
        assert len(lazy[k]) == n
        whole = lazy[k][0:n].columns
        assert all(np.array_equal(whole[c], eager[k][0:n].columns[c]) for c in whole)
        parts = [lazy[k][i : i + 3].columns["stage"] for i in range(0, n, 3)]
        assert np.array_equal(np.concatenate(parts), whole["stage"])


def test_rows_are_counted_from_the_array_that_sets_the_cells():
    """The first array a block gives sets its boundary cells, so the rows
    are counted from it alone; the others are read with the rows, not
    before."""
    da = pytest.importorskip("dask.array")
    reads: dict[str, int] = {}

    def counted(name, values):
        class Counted(np.ndarray):
            def __getitem__(self, key):
                out = np.asarray(self)[key]
                if out.size:
                    reads[name] = reads.get(name, 0) + 1
                return out

        return da.from_array(np.asarray(values, float).view(Counted), chunks=2, asarray=False)

    stage = counted("stage", [1.0, D, 3.0, D])
    cond = counted("cond", [1.0, D, D, D])
    rbot = counted("rbot", [0.0, D, 2.0, D])
    rows = _Rows(
        Riv.StressPeriodData, [cond, stage, rbot], ["cond", "stage", "rbot"], 0, (1, 1, 4), cells=1
    )
    assert reads == {"stage": 2}
    table = rows.table()
    assert reads == {"stage": 2}
    assert len(table) == 2
    cols = table[0:2].columns
    assert cols["cellid"].tolist() == [[0, 0, 0], [0, 0, 2]]
    assert cols["cond"].tolist() == [1.0, D]


def test_cells_are_read_once():
    """Converting and reading every row reads each chunk of the array that
    sets the boundary cells once."""
    da = pytest.importorskip("dask.array")
    reads: list[int] = []

    class Counted(np.ndarray):
        def __getitem__(self, key):
            out = np.asarray(self)[key]
            if out.size:
                reads.append(1)
            return out

    stage = np.where(np.arange(60) % 3 == 0, np.arange(60.0), D)
    rivg = Rivg(
        parent=_gwf(),
        stage={0: da.from_array(stage.view(Counted), chunks=20, asarray=False)},
        cond={0: da.from_array(np.where(stage == D, D, 1.0), chunks=20)},
        rbot={0: da.from_array(np.where(stage == D, D, stage - 1), chunks=20)},
    )
    table = grid_to_list(rivg).stress_period_data[0]
    cols = table[0 : len(table)].columns
    assert cols["stage"].tolist() == stage[stage != D].tolist()
    assert cols["rbot"].tolist() == (stage[stage != D] - 1).tolist()
    assert len(reads) == 3
    # the cells are held for one read: reading again reads them again
    again = table[0 : len(table)].columns
    assert again["stage"].tolist() == cols["stage"].tolist()
    assert again["rbot"].tolist() == cols["rbot"].tolist()
    assert len(reads) == 6


def test_mf6_gives_the_same_heads(function_tmpdir):
    """MF6 gives the same heads from a grid package and its list package."""
    from flopy4.mf6.gwf import Ic, Npf, Oc
    from flopy4.mf6.ims import Ims
    from flopy4.mf6.simulation import Simulation
    from flopy4.mf6.utils.time import Time

    rng = np.random.default_rng(2)
    stages = [np.where(rng.random(SHAPE) < 0.3, rng.random(SHAPE), D) for _ in range(2)]

    def run(ws, form):
        ims = Ims(models=["gwf"], linear_acceleration="bicgstab")
        tdis = Time(perlen=[1.0] * 3, nstp=[1] * 3)
        sim = Simulation(name="sim", workspace=ws, tdis=tdis, solutiongroup=[ims])
        nlay, nrow, ncol = SHAPE
        dis = Dis(nlay=nlay, nrow=nrow, ncol=ncol, delr=1.0, delc=1.0, top=0.0,
                  botm=[-1.0, -2.0, -3.0])  # fmt: skip
        gwf = Gwf(parent=sim, name="gwf", dis=dis)
        Ic(parent=gwf, strt=0.0)
        Npf(parent=gwf, icelltype=0, k=1.0)
        Chd(parent=gwf, stress_period_data={0: [[(0, 0, 0), 1.0]]})
        rivg = Rivg(
            parent=gwf,
            stage={0: stages[0], 2: stages[1]},
            cond={0: np.where(stages[0] == D, D, 1.0), 2: np.where(stages[1] == D, D, 2.0)},
            rbot={0: np.where(stages[0] == D, D, -0.5), 2: np.where(stages[1] == D, D, -0.5)},
        )
        if form == "list":
            gwf.riv = [grid_to_list(rivg)]
        Oc(parent=gwf, head_file="gwf.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL")]})
        sim.write()
        sim.run()
        return (ws / "gwf.hds").read_bytes()

    assert run(function_tmpdir / "grid", "grid") == run(function_tmpdir / "list", "list")


def test_periods_without_blocks_cost_nothing():
    """Converting reads the periods with a block, not every period."""
    import tracemalloc

    rng = np.random.default_rng(3)
    big = (4, 50, 50)
    stage = np.where(rng.random(big) < 0.3, 1.0, D)

    def peak(nper):
        gwf = Gwf(
            name="gwf",
            dis=Dis(nlay=4, nrow=50, ncol=50, delr=1.0, delc=1.0, top=0.0,
                    botm=[-1.0, -2.0, -3.0, -4.0]),
            dims={"nper": nper},
        )  # fmt: skip
        rivg = Rivg(
            parent=gwf,
            stage={0: stage, nper - 1: stage},
            cond={0: stage, nper - 1: stage},
            rbot={0: stage, nper - 1: stage},
        )
        tracemalloc.start()
        try:
            grid_to_list(rivg)
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    assert peak(400) < 1.5 * peak(4)
