"""Load the model inactive_cells.py writes (RIVG cond missing a value only in
an inactive cell) from <dir>, write it to <dir>/again, and run MF6 <mf6 path>."""
import sys,subprocess,warnings; warnings.simplefilter("ignore")
from pathlib import Path
from flopy4.mf6.simulation import Simulation
d=Path(sys.argv[1]); out=d/"again"; out.mkdir(exist_ok=True)
s=Simulation.load(d/"mfsim.nam"); print("loaded")
s.workspace=out; s.write(); print("written", (out/"m.rivg").exists() or sorted(p.name for p in out.iterdir()))
r=subprocess.run([sys.argv[2]],cwd=out,capture_output=True,text=True); print(r.stdout[-60:])
heads=[(p/"mfsim.lst").exists() for p in (d,out)]; print(heads)
