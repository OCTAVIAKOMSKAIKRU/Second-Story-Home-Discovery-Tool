"""Date codes like %-d only work on Linux and macOS; on Windows strftime raises ValueError."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_no_platform_specific_date_codes():
    bad = [f"{p.relative_to(ROOT)}:{i}" for p in ROOT.rglob("*.py") if ".venv" not in p.parts and "tests" not in p.parts
           for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"%[-#][a-zA-Z]", line)]
    assert not bad, f"use f'{{ts.day}} {{ts:%b %Y}}' instead: {bad}"
