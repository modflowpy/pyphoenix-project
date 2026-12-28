"""RIVG whose cond lacks a value only in an inactive cell: the check, and MF6."""
import sys,subprocess,warnings; warnings.simplefilter("ignore")
from pathlib import Path
import numpy as np, dask.array as da
from flopy4.mf6.gwf import *
from flopy4.mf6.gwf import Gwf
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.ims import Ims
from flopy4.mf6.utils.time import Time
from flopy4.mf6.constants import FILL_DNODATA as NO
import flopy4.mf6.package as P
w=Path(sys.argv[1]); 
def sim(wrap):
    s=Simulation(name="s",workspace=w,tdis=Time(perlen=[1.0],nstp=[1],tsmult=[1.0]))
    g=Gwf(parent=s,name="m",dis=Dis(nlay=1,nrow=1,ncol=4,top=np.ones((1,4)),botm=np.full((1,1,4),-10.),idomain=np.array([[[1,1,1,0]]])))
    Ic(parent=g,strt=0.0); Npf(parent=g,k=1.0,icelltype=0)
    Ims(parent=s,models=["m"]) 
    Rivg(parent=g,stage={0:wrap(np.array([1.,2.,3.,4.]))},cond={0:wrap(np.array([1.,1.,1.,NO]))},rbot={0:wrap(np.zeros(4))})
    return s
try: sim(lambda a:a); print("numpy accepted")
except Exception as e: print("numpy:",e)
s=sim(lambda a:da.from_array(a))
try: s.write(); print("lazy accepted")
except Exception as e: print("lazy:",e)
P.Package._check_lazy_periods=lambda self:None
s.write()
r=subprocess.run([sys.argv[2]],cwd=w,capture_output=True,text=True); print(r.stdout[-500:])
