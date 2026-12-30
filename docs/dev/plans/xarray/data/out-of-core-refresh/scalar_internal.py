"""A scalar kept as given: values written under INTERNAL, and which fields differ from the expanded one."""
import sys, tempfile, warnings
from pathlib import Path
import attrs, numpy as np
from flopy4.mf6._types import array_eq
from flopy4.mf6.gwf import Gwf, Ic, Npf
from flopy4.mf6.utils.grid import StructuredGrid
from flopy4.mf6.write_context import WriteContext
warnings.simplefilter("ignore")
grid = StructuredGrid(nlay=2, nrow=3, ncol=4, delr=np.ones(4), delc=np.ones(3), top=np.ones((3, 4)), botm=np.stack([np.full((3, 4), -i - 1.0) for i in range(2)]))
dims = {"nper": 1, **grid.dims}
def full(): return Npf(parent=Gwf(name="m", dis=grid, dims=dims), dims=dims, icelltype=0, k=1.0)
def attached():
    n = Npf(icelltype=0, k=1.0); Gwf(name="m", dis=grid, dims=dims, npf=n); return n
for name, f in (("dims at construction", full), ("attached later", attached)):
    n = f(); d = Path(tempfile.mkdtemp(dir=sys.argv[1])); n.filename = str(d / "x.npf")
    n.write(context=WriteContext(array_format="internal"))
    print(name, type(n.icelltype).__name__); print((d / "x.npf").read_text())
a, b = full(), attached()
print("equal:", a == b, "| icelltype, k by array_eq:", array_eq(a.icelltype, b.icelltype), array_eq(a.k, b.k))
for f in attrs.fields(Npf):
    if f.eq and not array_eq(getattr(a, f.name, None), getattr(b, f.name, None)): print("differs:", f.name, type(getattr(a, f.name)).__name__, type(getattr(b, f.name)).__name__)
