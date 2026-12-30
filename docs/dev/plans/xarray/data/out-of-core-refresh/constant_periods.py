"""RIVG with stage given as one value, so it sets every active cell, and cond
missing values in some: the check, and MF6 with the check off."""
import sys,subprocess,warnings; warnings.simplefilter("ignore")
from pathlib import Path
import numpy as np
from flopy4.mf6.gwf import Gwf,Dis,Ic,Npf,Rivg
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.ims import Ims
from flopy4.mf6.utils.time import Time
from flopy4.mf6.constants import FILL_DNODATA as NO
import flopy4.mf6.package as P
TWO=np.array([1.,1.,NO,NO])
def run(d,idomain,periods,**f):
    d.mkdir(parents=True,exist_ok=True)
    s=Simulation(name="s",workspace=d,tdis=Time(perlen=[1.0]*periods,nstp=[1]*periods,tsmult=[1.0]*periods))
    g=Gwf(parent=s,name="m",dis=Dis(nlay=1,nrow=1,ncol=4,top=np.ones((1,4)),botm=np.full((1,1,4),-10.),idomain=np.array([[idomain]])))
    Ic(parent=g,strt=0.0); Npf(parent=g,k=1.0,icelltype=0); Ims(parent=s,models=["m"])
    Rivg(parent=g,print_input=True,print_flows=True,**f)
    check=P.Package._check_grid_periods
    try: s.write(); print(d.name,"accepted")
    except ValueError as e: print(d.name,"rejected:",e)
    P.Package._check_grid_periods=lambda self:None
    try: s.write()
    finally: P.Package._check_grid_periods=check
    r=subprocess.run([sys.argv[2]],cwd=d,capture_output=True,text=True); print("  mf6:",r.stdout.strip()[-200:].splitlines()[-1])
    for p in d.glob("*.lst"):
        for l in p.read_text().splitlines():
            if "E+30" in l.upper(): print("   ",l.strip())
w=Path(sys.argv[1])
run(w/"missing",[1,1,1,1],1,stage={0:1.0},cond={0:TWO},rbot={0:0.0})
run(w/"inactive",[1,1,0,0],1,stage={0:1.0},cond={0:TWO},rbot={0:0.0})
run(w/"constant_second",[1,1,1,1],1,stage={0:TWO},cond={0:1.0},rbot={0:0.0})
run(w/"forward",[1,1,1,1],2,stage={0:TWO,1:1.0},cond={0:TWO},rbot={0:0.0,1:0.0})
