"""
A Markdown summary of the round trip's JUnit XML results, for a workflow
run's summary page:

    python summary.py "MODFLOW 6 autotest=autotest.xml" "Round trip=roundtrip.xml" ...

Each argument is a stage's label and its results file; a missing file is
reported as not run. For each stage: passed, skipped and failed counts, then
each failed case with the first line of its message.
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_FAILED = 50


def stage(label: str, path: Path) -> tuple[str, list[str]]:
    """A stage's table row and its failed cases."""
    if not path.is_file():
        return f"| {label} | not run | | | |", []
    root = ET.parse(path).getroot()
    counts = {"passed": 0, "skipped": 0, "failed": 0}
    failed = []
    for case in root.iter("testcase"):
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        if bad is not None:
            counts["failed"] += 1
            msg = (bad.get("message") or bad.text or "").strip().splitlines()
            failed.append(f"- `{case.get('name')}`: {msg[0][:200] if msg else ''}")
        elif case.find("skipped") is not None:
            counts["skipped"] += 1
        else:
            counts["passed"] += 1
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    time = float(suite.get("time", 0)) if suite is not None else 0.0
    row = (
        f"| {label} | {counts['passed']} | {counts['skipped']} | {counts['failed']} "
        f"| {time / 60:.0f} min |"
    )
    return row, failed


def main(args: list[str]) -> str:
    rows = ["| Stage | Passed | Skipped | Failed | Time |", "|---|---|---|---|---|"]
    failures = []
    for arg in args:
        label, _, file = arg.partition("=")
        row, failed = stage(label, Path(file))
        rows.append(row)
        if failed:
            failures += [f"\n**{label}: failed**\n"] + failed[:MAX_FAILED]
            if len(failed) > MAX_FAILED:
                failures.append(f"- ... and {len(failed) - MAX_FAILED} more")
    return "\n".join(rows + failures) + "\n"


if __name__ == "__main__":
    print(main(sys.argv[1:]))
