"""
NetCDF input for each simulation kept by MODFLOW 6's autotest, written by
MODFLOW 6 (export) and by flopy4: each run and compared with the original
text input run, and the two files' arrays compared with each other and
with flopy3's.

    pytest test/mf6_roundtrip/test_mf6_netcdf.py --mf6-keep-dir <dir>
        --mf6-dfn-dir <modflow6>/doc/mf6io/mf6ivar/dfn
        --variants structured,layered

A failed case's original input is also re-run unchanged (a control), as in
test_mf6_roundtrip.py.
"""

import pytest

from .netcdf_roundtrip import netcdf_roundtrip
from .roundtrip import RoundTripSkip, control_note


def test_netcdf_roundtrip(kept, variant, work, request):
    opt = request.config.getoption
    run = dict(mf6=opt("--mf6"), mpiexec=opt("--mpiexec"), timeout=opt("--run-timeout"))
    try:
        problems = netcdf_roundtrip(kept, work, variant, flopy3=not opt("--no-flopy3"), **run)
    except RoundTripSkip as e:
        pytest.skip(str(e))
    if problems:
        problems.append(control_note(kept, work, **run))
    assert not problems, "\n".join(problems)
