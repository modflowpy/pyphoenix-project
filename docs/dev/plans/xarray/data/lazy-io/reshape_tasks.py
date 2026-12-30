"""Tasks and time to compute a grid array flattened and shaped back, by how
the flat array is chunked."""
import time

import dask.array as da

shape = (10, 400, 300)
x = da.random.random(shape, chunks=(2, 90, 120))  # chunks not aligned with the shape


def run(label, flat):
    back = flat.reshape(shape)
    n = len(dict(back.__dask_graph__()))
    t = time.perf_counter()
    for _ in range(5):
        back.compute()
    print(f"{label}: flat chunks {flat.chunks[0][:3]}..., {n} tasks, {(time.perf_counter() - t) / 5:.3f} s")


print(f"source alone: {len(dict(x.__dask_graph__()))} tasks")
t = time.perf_counter()
for _ in range(5):
    x.compute()
print(f"source alone: {(time.perf_counter() - t) / 5:.3f} s")
run("reshape(-1)", x.reshape(-1))
run("whole layers, then reshape(-1)", x.rechunk((2, -1, -1)).reshape(-1))
