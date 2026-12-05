"""
Run selected MODFLOW 6 autotest tests, keeping their workspaces, then the
round trip over just those:

    python test/mf6_roundtrip/scoped.py --mf6-repo <modflow6> [--netcdf]
        -- test_gwf_csub_obs.py -k csub_obs01

Arguments after `--` select the MODFLOW 6 tests, as for its pytest. The
autotest runs in MODFLOW 6's environment (`--mf6-python`, by default its
pixi environment) with the mf6_keep plugin; the round trip runs in this
one. With `--netcdf`, the NetCDF comparisons run too; with `--mpiexec`,
parallel tests run (its folder is put first on the autotest's PATH).
"""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
TEST_DIR = HERE.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("--mf6-repo", type=Path, required=True)
    parser.add_argument("--mf6-python", type=Path, default=None)
    parser.add_argument("--keep-dir", type=Path, default=None)
    parser.add_argument("--variants", default="ascii")
    parser.add_argument("--netcdf", action="store_true")
    parser.add_argument("--mpiexec", default=None)
    parser.add_argument("selection", nargs="*", help="MODFLOW 6 autotest selection")
    args = parser.parse_args(argv)

    repo = args.mf6_repo.resolve()
    exe = ".exe" if sys.platform == "win32" else ""
    python = args.mf6_python or (
        repo / ".pixi" / "envs" / "default" / ("python.exe" if exe else "bin/python")
    )
    keep = (args.keep_dir or Path(tempfile.mkdtemp(prefix="mf6_keep_"))).resolve()
    mf6 = repo / "bin" / f"mf6{exe}"

    env = dict(os.environ, PYTHONPATH=str(TEST_DIR))
    if args.mpiexec:
        # MODFLOW 6's autotest runs `mpiexec` from PATH
        mpi_bin = str(Path(args.mpiexec).resolve().parent)
        env["PATH"] = os.pathsep.join([mpi_bin, env.get("PATH", "")])
    autotest = [str(python), "-m", "pytest", "-p", "mf6_roundtrip.mf6_keep"]
    autotest += ["--mf6-roundtrip-exclude", "--mf6-keep", str(keep)]
    if args.netcdf:
        autotest.append("--netcdf")
    if args.mpiexec:
        autotest.append("--parallel")
    autotest += args.selection
    print("autotest:", " ".join(autotest), flush=True)
    # a failed MODFLOW 6 test is still kept (its round trip skips it as an
    # error test); stop only if nothing was selected or kept
    code = subprocess.run(autotest, cwd=repo / "autotest", env=env).returncode
    if code in (2, 3, 4, 5):  # interrupted, internal or usage error, none collected
        print(f"autotest exited with {code}; no round trip", file=sys.stderr)
        return code
    if not keep.is_dir() or not any(p.is_dir() for p in keep.iterdir()):
        print(f"no workspace kept in {keep}; no round trip", file=sys.stderr)
        return 1

    common = ["--mf6-keep-dir", str(keep), "--mf6", str(mf6)]
    if args.mpiexec:
        common += ["--mpiexec", args.mpiexec]
    runs = [[str(HERE / "test_mf6_roundtrip.py"), "--variants", args.variants]]
    if args.netcdf:
        dfn = repo / "doc" / "mf6io" / "mf6ivar" / "dfn"
        runs.append(
            [str(HERE / "test_mf6_netcdf.py"), "--mf6-dfn-dir", str(dfn)]
            + ["--variants", "structured,layered"]
        )
    status = 0
    for run in runs:
        cmd = [sys.executable, "-m", "pytest", *run, *common]
        print("round trip:", " ".join(cmd), flush=True)
        status = subprocess.run(cmd).returncode or status
    print(f"kept workspaces: {keep}")
    return status


if __name__ == "__main__":
    sys.exit(main())
