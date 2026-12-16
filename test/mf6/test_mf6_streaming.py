"""Writing lazy arrays a few chunks at a time."""

import tracemalloc
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
import xarray as xr

from flopy4.mf6.codec.writer import dump, dumps
from flopy4.mf6.codec.writer.filters import array2text
from flopy4.mf6.external import write_external_arrays
from flopy4.mf6.gwf import Npf
from flopy4.mf6.lazy import Slabs, is_lazy
from flopy4.mf6.write_context import ArrayIO, WriteContext

dask = pytest.importorskip("dask")
da = pytest.importorskip("dask.array")

FORMATS = ["internal", "open/close", "binary"]


@pytest.fixture(autouse=True)
def synchronous():
    with dask.config.set(scheduler="synchronous"):
        yield


def _counted(shape, chunks):
    """A lazy array of distinct values, and how often each chunk is computed."""
    counts: Counter = Counter()

    def make(block_info=None):
        where = block_info[None]["array-location"]
        counts[block_info[None]["chunk-location"]] += 1
        index = np.ogrid[tuple(slice(*w) for w in where)]
        strides = np.cumprod([1, *shape[:0:-1]])[::-1]
        return sum(i * s for i, s in zip(index, strides)) + 0.5

    chunks = da.core.normalize_chunks(chunks, shape)
    return da.map_blocks(make, chunks=chunks, dtype=float, meta=np.empty((0,) * len(shape))), counts


def _npf(shape, k, workspace):
    nlay, nrow, ncol = shape
    dims = {"nlay": nlay, "nrow": nrow, "ncol": ncol, "nodes": nlay * nrow * ncol}
    icelltype = da.zeros(shape, chunks=(1, nrow, ncol), dtype=int)
    return Npf(dims=dims, icelltype=icelltype, k=k, filename=workspace / "m.npf")


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("chunks", [(1, 3, 4), (2, 3, 4), (4, 2, 2), (1, 1, 4)])
def test_each_chunk_computed_once(fmt, chunks, tmp_path):
    """A write computes each chunk once, also one spanning layers."""
    k, counts = _counted((4, 3, 4), chunks)
    _npf(k.shape, k, tmp_path).write(context=WriteContext(array_format=fmt))
    assert len(counts) == k.npartitions
    assert set(counts.values()) == {1}


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("source", [(2, 3, 4), (4, 3, 2)])
def test_each_source_chunk_computed_once(fmt, source, tmp_path):
    """A write computes each chunk once, also of an array the one written
    is computed from, chunked otherwise, if the layers fit in memory."""
    k, counts = _counted((4, 3, 4), source)
    _npf(k.shape, k.rechunk((1, 3, 2)), tmp_path).write(context=WriteContext(array_format=fmt))
    assert len(counts) == k.npartitions
    assert set(counts.values()) == {1}


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("chunks", [(1, 3, 4), (2, 3, 4), (4, 2, 2)])
def test_lazy_write_matches_numpy(fmt, chunks, tmp_path):
    """A lazy array's files have the values a numpy array's do."""
    k, _ = _counted((4, 3, 4), chunks)
    files = []
    for name, values in (("lazy", k), ("numpy", k.compute())):
        (tmp_path / name).mkdir()
        _npf(k.shape, values, tmp_path / name).write(context=WriteContext(array_format=fmt))
        # a binary file's header has the array's shape, flat for numpy
        files.append(
            {
                p.name: p.read_bytes()[52:] if p.suffix == ".bin" else p.read_text().split()
                for p in (tmp_path / name).iterdir()
            }
        )
    assert files[0] == files[1]


class _Lazy:
    """A lazy array that isn't dask's, recording what it computes."""

    def __init__(self, data, chunks, computed=None):
        self._data, self.chunks = data, chunks
        self.shape, self.ndim, self.dtype = data.shape, data.ndim, data.dtype
        self.computed = [] if computed is None else computed

    def __getitem__(self, key):
        return _Lazy(self._data[key], self.chunks, self.computed)

    def compute(self):
        self.computed.append(self.shape)
        return self._data


@pytest.mark.parametrize(
    "size, computed",
    [("96B", [(2, 2, 3), (2, 2, 3), (1, 2, 3)]), ("200B", [(4, 2, 3), (1, 2, 3)])],
)
def test_slabs_of_another_lazy_array(size, computed):
    """Any array with `chunks` and `compute` is read by slab, once each, a
    slab as many chunks as fit in dask's chunk size."""
    values = np.arange(30.0).reshape(5, 2, 3)
    lazy = _Lazy(values, ((2, 2, 1), (2,), (3,)))
    assert is_lazy(lazy) and not is_lazy(values)
    with dask.config.set({"array.chunk-size": size}):
        layers = Slabs(lazy)
        for k in range(5):
            np.testing.assert_array_equal(layers[k], values[k])
        assert lazy.computed == computed
        assert "".join(array2text(lazy)) == "".join(array2text(values))


def test_skipped_chunks_are_in_no_slab():
    """A chunk holding only skipped indices isn't computed, nor joins its
    neighbors in a slab; a skipped index read anyway is computed alone."""
    values = np.arange(30.0).reshape(5, 2, 3)
    lazy = _Lazy(values, ((1, 1, 1, 1, 1), (2,), (3,)))
    with dask.config.set({"array.chunk-size": "1MiB"}):
        layers = Slabs(lazy, skip={1, 3})
        for k in (0, 2, 4):
            np.testing.assert_array_equal(layers[k], values[k])
        assert lazy.computed == [(1, 2, 3)] * 3
        np.testing.assert_array_equal(layers[3], values[3])
        assert lazy.computed == [(1, 2, 3)] * 4


def test_lazy_scalar_is_written():
    """A lazy array of one value has it after its INTERNAL record."""
    text = dumps({"griddata": {"k": xr.DataArray(da.from_array(np.array(2.5)))}})
    assert text.split()[2:5] == ["K", "INTERNAL", "2.5"]


def _peak(write):
    write()  # imports and caches
    tracemalloc.start()
    try:
        write()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


# How much peaks may differ: half of what the 48 more chunks' values take.
# What other tests leave in the process, and text's threads, make it vary.
LIMIT = 24 * 20_000 * 8


@pytest.mark.parametrize("fmt", FORMATS)
def test_peak_does_not_grow_with_layers(fmt, tmp_path):
    """Writing more layers of one size takes no more memory than dask's
    chunk size. Not LAYERED, else each layer is a file of its own, which
    takes some to keep track of."""
    layer = 100 * 200 * 8
    whole = ArrayIO(layered=False)
    context = WriteContext(array_format=fmt, arrays={"k": whole, "icelltype": whole})
    peaks = []
    for nlay in (16, 64):
        k, _ = _counted((nlay, 100, 200), (1, 100, 200))
        npf = _npf(k.shape, k, tmp_path)
        with dask.config.set({"array.chunk-size": layer}):
            peaks.append(_peak(lambda: npf.write(context=context)))
    assert peaks[1] - peaks[0] < LIMIT


@pytest.mark.parametrize("fmt", FORMATS)
def test_flat_array_peak_does_not_grow(fmt, tmp_path):
    """Writing a longer array that isn't on layers takes no more memory
    than dask's chunk size."""
    context = WriteContext(array_format=fmt)
    chunk = 20_000
    peaks = []
    for n in (16, 64):
        k, _ = _counted((n * chunk,), chunk)

        def write():
            data = {"griddata": {"k": xr.DataArray(k, dims=("nodes",))}}
            data = write_external_arrays(data, tmp_path, Path("m.npf"), "npf", context)
            with (tmp_path / "m.npf").open("w") as f:
                dump(data, f, context)

        with dask.config.set({"array.chunk-size": chunk * 8}):
            peaks.append(_peak(write))
    assert peaks[1] - peaks[0] < LIMIT
