"""
NetCDF input for each simulation kept by MODFLOW 6's autotest, written by
MODFLOW 6 (export) and by flopy4: each run and compared with the original
text input run, and the two files' arrays compared with each other and
with flopy3's.

    pytest test/mf6_roundtrip/test_mf6_netcdf.py --mf6-keep-dir <dir>
        --mf6-dfn-dir <modflow6>/doc/mf6io/mf6ivar/dfn
        --variants structured,layered
"""

import pytest

from .netcdf_roundtrip import netcdf_roundtrip
from .roundtrip import RoundTripSkip


def test_netcdf_roundtrip(kept, variant, work, request):
    opt = request.config.getoption
    try:
        problems = netcdf_roundtrip(
            kept,
            work,
            variant,
            mf6=opt("--mf6"),
            mpiexec=opt("--mpiexec"),
            timeout=opt("--run-timeout"),
            flopy3=not opt("--no-flopy3"),
        )
    except RoundTripSkip as e:
        pytest.skip(str(e))
    assert not problems, "\n".join(problems)
