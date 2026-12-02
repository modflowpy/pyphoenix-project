"""
Can flopy4 reproduce MODFLOW 6's test results? Each test workspace kept by
MODFLOW 6's autotest (`pytest -p mf6_roundtrip.mf6_keep --mf6-keep <dir>`)
is re-written with flopy4 in each variant, re-run, and its output compared with the original run's.

    pytest test/mf6_roundtrip/test_mf6_roundtrip.py --mf6-keep-dir <dir>
        [--variants ascii,structured,layered]

A passed or skipped case's work folder is deleted; with --keep-failed <dir>
a failed case's is kept, and with --keep <dir> every case's.
"""

import pytest

from .roundtrip import RoundTripSkip, roundtrip


def test_roundtrip(kept, variant, work, request):
    opt = request.config.getoption
    try:
        problems = roundtrip(
            kept,
            work,
            variant,
            mf6=opt("--mf6"),
            mpiexec=opt("--mpiexec"),
            timeout=opt("--run-timeout"),
        )
    except RoundTripSkip as e:
        pytest.skip(str(e))
    assert not problems, "\n".join(problems)
