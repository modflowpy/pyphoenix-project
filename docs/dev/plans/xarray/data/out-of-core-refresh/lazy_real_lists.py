"""Real models with lists in files of their own: a lazy load's values equal
an eager one's, and it writes the same model, elsewhere and in place.
lazy_real_lists.py <empty dir> (run from a worktree, with its test directory on PYTHONPATH)"""
import sys, re, shutil, warnings, time
from pathlib import Path
import attrs, numpy as np
from modflow_devtools.models import copy_to
from flopy4.mf6.component import Component
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.lazy_list import LazyTable
from flopy4.mf6.lazy_load import ListFile as ArrayFile
def is_lazy(v): return isinstance(v, LazyTable) and v.lazy
from flopy4.mf6.simulation import Simulation
from mf6.test_mf6_load_all_models import KNOWN_PASSING
root = Path(sys.argv[1]); root.mkdir(parents=True)
read, reads = ArrayFile.read, [0]
def counted(self, a, b): reads[0] += (a, b) != (0, 1); return read(self, a, b)
ArrayFile.read = counted
def arrays(c, path=""):
    for name, child in c._children.items(): yield from arrays(child, f"{path}/{name}")
    for f in attrs.fields(type(c)):
        v = getattr(c, f.name, None)
        todo = [(f"{path}.{f.name}", v)]
        while todo:
            p, v = todo.pop()
            if isinstance(v, dict): todo += [(f"{p}[{k}]", x) for k, x in v.items()]
            elif isinstance(v, (ItemTable, list)) and f.metadata.get("fill_forward"): yield p, v
def same(a, b):
    a, b = dict(a), dict(b); bad = []
    for k in a.keys() | b.keys():
        if k not in a or k not in b: bad.append(k); continue
        if len(a[k]) != len(b[k]) or list(a[k]) != list(b[k]): bad.append(k)
    return bad
used = nlazy = problems = 0
for m in sorted(m for m in KNOWN_PASSING if "/large/" not in m):
    ws = root / re.sub(r"\W", "_", m)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore"); copy_to(ws, m)
    except Exception as e: continue
    texts = [p for p in ws.rglob("*") if p.is_file() and p.stat().st_size < 50e6 and b"OPEN/CLOSE" in p.read_bytes().upper()]
    nams = list(ws.rglob("mfsim.nam"))
    if not texts or not nams: shutil.rmtree(ws, ignore_errors=True); continue
    try:
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            eager, reads[0] = Simulation.load(nams[0]), 0
            lazy = Simulation.load(nams[0], chunks="auto")
            on_load = reads[0]
            n = sum(is_lazy(v) for _, v in arrays(lazy))
            if not n: shutil.rmtree(ws, ignore_errors=True); continue
            used += 1; nlazy += n
            bad = same(arrays(eager), arrays(lazy))
            before = {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}
            w.clear(); reads[0] = 0
            lazy.workspace = root / "out"; lazy.write(); on_write = reads[0]; lw = len(w)
            msgs = {str(x.message)[:110].replace(str(root), "") for x in w}
            bad += ["out " + b for b in same(arrays(eager), arrays(Simulation.load(root / "out" / nams[0].name)))]
            lazy.workspace = nams[0].parent; lazy.write()
            bad += ["in place " + b for b in same(arrays(eager), arrays(Simulation.load(nams[0])))]
        print(f"{m}: {n} lazy, reads on load {on_load}, on write {on_write}, warned {lw}", "BAD " + str(bad[:4]) if bad else "", *msgs, sep="\n    " if msgs else " ", flush=True)
        problems += bool(bad)
    except Exception as e:
        problems += 1; print(m, "FAILED", type(e).__name__, str(e)[:300], flush=True)
    shutil.rmtree(ws, ignore_errors=True); shutil.rmtree(root / "out", ignore_errors=True)
print(used, "models,", nlazy, "lazy lists,", problems, "with problems")
