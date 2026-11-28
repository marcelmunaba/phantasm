from pathlib import Path

import pytest

from phantasm.cli import scan

FIXTURES = Path(__file__).parent / "fixtures"
ALL_FIXTURES = sorted(p.name for p in FIXTURES.iterdir() if p.is_dir())


@pytest.fixture
def scan_fixture():
    """Scan a fixture server by folder name. Reads code only; fixtures are never imported."""
    return lambda name: scan(FIXTURES / name)


def line_of(fixture: str, needle: str, file: str = "server.py") -> int:
    """1-based line of the first line in a fixture file containing `needle`."""
    for i, line in enumerate((FIXTURES / fixture / file).read_text().splitlines(), start=1):
        if needle in line:
            return i
    raise AssertionError(f"{needle!r} not in {fixture}/{file}")
