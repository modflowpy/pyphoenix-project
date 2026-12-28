"""Text of small lists: an empty period, mixed periods, several blocks. Run on two branches and diff."""
import warnings; warnings.simplefilter("ignore")
from flopy4.mf6.codec.writer import dumps
from flopy4.mf6.converter.egress.unstructure import unstructure_component as u
from flopy4.mf6.gwf import Wel, Sfr, Chd, Oc
from flopy4.mf6.tdis import Tdis
reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03, 1, 1.0, 0)
for c in (
    Wel(stress_period_data={0: [[(0, 0, 0), 1.0]], 1: [], 3: [[(0, 0, 1), 2.0]]}),
    Wel(boundnames=True, auxiliary=["a"], stress_period_data={0: [[(0, 0, 0), 1.0, 2.0, "x y"], [(0, 0, 1), "ts", 2.0]]}),
    Sfr(packagedata=[(0, None, *reach), (1, (0, 0, 0), *reach)], connectiondata=[(0, ((1, -1),)), (1, ((0, 1),))]),
    Tdis(nper=2, perioddata=[(1.0, 1, 1.0), (2.0, 3, 1.2)]),
):
    print(dumps(u(c)).replace(" \n", "~\n"), "=====")
print(repr(dumps({"a": {"x": []}, "b": {"x": [(1, 2)], "y": 3}})))
