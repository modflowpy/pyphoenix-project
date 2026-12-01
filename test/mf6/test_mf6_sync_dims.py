"""Dimensions counting a list's rows follow the list when it's mutated in place."""

import pytest

from flopy4.mf6.gwf import Disv
from flopy4.mf6.tdis import Tdis
from flopy4.mf6.utl.ats import Ats


def _disv() -> Disv:
    return Disv(
        nlay=1,
        vertices=[(0, 0.0, 0.0), (1, 1.0, 0.0), (2, 1.0, 1.0), (3, 0.0, 1.0)],
        cell2d=[(0, 0.5, 0.5, 4, (0, 1, 2, 3))],
        top=1.0,
        botm=0.0,
    )


def test_get_dims_follows_appended_rows():
    d = _disv()
    assert (d.nvert, d.ncpl) == (4, 1)
    d.vertices.append(d.Vertices(iv=4, xv=2.0, yv=0.0))
    d.cell2d.append(d.Cell2d(icell2d=1, xc=1.5, yc=0.5, ncvert=3, icvert=(1, 4, 2)))
    dims = d.get_dims()
    assert (dims["nvert"], dims["ncpl"], dims["nodes"]) == (5, 2, 2)
    assert (d.nvert, d.ncpl) == (5, 2)


def test_get_dims_follows_removed_rows():
    d = _disv()
    d.vertices.pop()
    assert d.get_dims()["nvert"] == 3


def test_write_follows_appended_rows(tmp_path):
    d = _disv()
    d.vertices.append(d.Vertices(iv=4, xv=2.0, yv=0.0))
    d.filename = tmp_path / "x.disv"
    d.write()
    text = d.filename.read_text().upper()
    assert any(line.split() == ["NVERT", "5"] for line in text.splitlines())


def test_tdis_nper_follows_appended_rows():
    t = Tdis(nper=1, perioddata=[(1.0, 1, 1.0)])
    t.perioddata.append(t.Perioddata(perlen=2.0, nstp=2, tsmult=1.0))
    assert t.get_dims()["nper"] == 2


def test_bounded_dim_is_not_overwritten():
    a = Ats(maxats=3, perioddata=[(0, 1.0, 0.1, 2.0, 2.0, 2.0)])
    a.perioddata.append(a.Perioddata(1, 1.0, 0.1, 2.0, 2.0, 2.0))
    a._sync_dims()
    assert a.maxats == 3


def test_bounded_dim_raises_when_exceeded():
    a = Ats(maxats=1, perioddata=[(0, 1.0, 0.1, 2.0, 2.0, 2.0)])
    a.perioddata.append(a.Perioddata(1, 1.0, 0.1, 2.0, 2.0, 2.0))
    with pytest.raises(ValueError, match="maxats"):
        a._sync_dims()


def test_resolve_dims_follows_appended_rows():
    from flopy4.mf6.gwf import Gwf, Npf

    d = _disv()
    gwf = Gwf(dis=d)
    npf = Npf(parent=gwf)
    assert gwf.resolve_dims("nvert")["nvert"] == 4
    assert npf.resolve_dims("nvert")["nvert"] == 4
    d.vertices.append(d.Vertices(iv=4, xv=2.0, yv=0.0))
    assert gwf.resolve_dims("nvert")["nvert"] == 5
    assert npf.resolve_dims("nvert")["nvert"] == 5


def test_resolve_dims_uses_own_dims_without_provider():
    from flopy4.mf6.gwf import Npf

    npf = Npf(dims={"nlay": 3})
    assert npf.resolve_dims("nlay") == {"nlay": 3}


def test_resolve_dims_accepts_own_dims_equal_to_provider():
    from flopy4.mf6.gwf import Gwf, Npf

    gwf = Gwf(dis=_disv())
    npf = Npf(parent=gwf, dims={"nvert": 4})
    assert npf.resolve_dims("nvert") == {"nvert": 4}


def test_resolve_dims_raises_when_own_dims_conflict_with_parent():
    from flopy4.mf6.gwf import Gwf, Npf

    gwf = Gwf(dis=_disv())
    npf = Npf(parent=gwf, dims={"nvert": 99})
    with pytest.raises(ValueError, match="nvert=99"):
        npf.resolve_dims("nvert")
    with pytest.raises(ValueError, match="nvert=99"):
        npf.resolve_dims()


def test_resolve_dims_raises_when_provider_changes_under_own_dims():
    """A child loaded with dims is stale once the grid changes."""
    from flopy4.mf6.gwf import Gwf, Npf

    d = _disv()
    gwf = Gwf(dis=d)
    npf = Npf(parent=gwf, dims={"nvert": 4})
    assert npf.resolve_dims("nvert") == {"nvert": 4}
    d.vertices.append(d.Vertices(iv=4, xv=2.0, yv=0.0))
    with pytest.raises(ValueError, match="nvert=4"):
        npf.resolve_dims("nvert")


def test_assigning_dim_that_disagrees_with_rows_raises():
    t = Tdis(nper=2, perioddata=[(1.0, 1, 1.0), (2.0, 2, 1.0)])
    with pytest.raises(ValueError, match="nper=5 but 2 rows"):
        t.nper = 5
    assert t.nper == 2


def test_assigning_dim_that_agrees_with_rows():
    t = Tdis(nper=1, perioddata=[(1.0, 1, 1.0)])
    t.perioddata.append(t.Perioddata(perlen=2.0, nstp=2, tsmult=1.0))
    t.nper = 2
    assert t.nper == 2


def test_assigning_bounded_dim():
    a = Ats(maxats=3, perioddata=[(0, 1.0, 0.1, 2.0, 2.0, 2.0), (1, 1.0, 0.1, 2.0, 2.0, 2.0)])
    a.maxats = 5
    assert a.maxats == 5
    with pytest.raises(ValueError, match="maxats"):
        a.maxats = 1


def test_assigning_dim_without_rows():
    t = Tdis(perioddata=None)
    t.nper = 4
    assert t.nper == 4


def test_dim_read_follows_appended_rows():
    t = Tdis(perioddata=[(1.0, 1, 1.0), (2.0, 1, 1.0)])
    t.perioddata.append(t.perioddata[0])
    assert t.nper == 3
    d = _disv()
    d.vertices.pop()
    assert d.nvert == 3


def test_dim_read_follows_reassigned_list():
    t = Tdis(perioddata=[(1.0, 1, 1.0)])
    t.perioddata = [(1.0, 1, 1.0), (2.0, 1, 1.0)]
    assert t.nper == 2


def _sfr():
    from flopy4.mf6.gwf import Sfr

    reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03)
    return Sfr(
        packagedata=[(0, (0, 0, 0), *reach, 1, 1.0, 0), (1, (0, 0, 1), *reach, 1, 1.0, 0)],
        connectiondata=[(0, ((1, -1),)), (1, ((0, 1),))],
    )


def test_dim_read_raises_when_lists_disagree():
    s = _sfr()
    assert s.nreaches == 2
    s.connectiondata.pop()
    with pytest.raises(ValueError, match="nreaches"):
        s.nreaches
    with pytest.raises(ValueError, match="nreaches"):
        s._sync_dims()


def test_explicit_dim_disagreeing_with_rows_raises():
    with pytest.raises(ValueError, match="nper=3 but 2 rows"):
        Tdis(nper=3, perioddata=[(1.0, 1, 1.0), (2.0, 1, 1.0)])


def test_bounded_dim_read_is_declared_value():
    a = Ats(maxats=3, perioddata=[(0, 1.0, 0.1, 2.0, 2.0, 2.0)])
    a.perioddata.append(a.Perioddata(1, 1.0, 0.1, 2.0, 2.0, 2.0))
    assert a.maxats == 3
