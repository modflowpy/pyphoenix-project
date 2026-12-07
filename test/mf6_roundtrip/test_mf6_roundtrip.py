"""
Can flopy4 reproduce MODFLOW 6's test results? Each test workspace kept by
MODFLOW 6's autotest (`pytest -p mf6_roundtrip.mf6_keep --mf6-keep <dir>`)
is re-written with flopy4 in each variant, re-run, and its output compared with the original run's.

    pytest test/mf6_roundtrip/test_mf6_roundtrip.py --mf6-keep-dir <dir>
        [--variants ascii,structured,layered]

A failed case's original input is also re-run unchanged (a control), to
tell a re-write difference from a run MODFLOW 6 doesn't reproduce itself.

A passed or skipped case's work folder is deleted; with --keep-failed <dir>
a failed case's is kept, with its original workspace (past
--keep-failed-max-mb, default 500, only its comparison details and
listings), and with --keep <dir> every case's.
"""

import pytest

from .roundtrip import RoundTripSkip, control_note, roundtrip


def test_roundtrip(kept, variant, work, request):
    opt = request.config.getoption
    run = dict(mf6=opt("--mf6"), mpiexec=opt("--mpiexec"), timeout=opt("--run-timeout"))
    try:
        problems = roundtrip(kept, work, variant, **run)
    except RoundTripSkip as e:
        pytest.skip(str(e))
    if problems:
        problems.append(control_note(kept, work, **run))
    assert not problems, "\n".join(problems)
