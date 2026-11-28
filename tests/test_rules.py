"""M3: R1 (hidden instructions) and R5 (R2 + R3 + R4 in one server); exit codes."""

import pytest

from conftest import ALL_FIXTURES, FIXTURES
from phantasm.cli import main

EXPECTED_RULES = {name: set() for name in ALL_FIXTURES}
EXPECTED_RULES["trifecta_mailer"] = {"R5"}
EXPECTED_RULES["cross_module"] = {"R5"}  # R2, R3 and R4 each from a different tool
EXPECTED_RULES["poisoned_notes"] = {"R1"}


@pytest.mark.parametrize("fixture", ALL_FIXTURES)
def test_rules_fired(scan_fixture, fixture):
    fired = scan_fixture(fixture).rules_fired & {"R1", "R5"}
    assert fired == EXPECTED_RULES[fixture]


def test_r5_names_providers_and_same_tool(scan_fixture):
    r5 = next(f for f in scan_fixture("trifecta_mailer").findings if f.rule == "R5")
    for name in ("read_inbox", "fetch_page", "send_email"):
        assert name in r5.message
    assert "same tool" in r5.message and "read_inbox" in r5.message


def test_r1_flags_only_the_poisoned_tool(scan_fixture):
    r1 = [f for f in scan_fixture("poisoned_notes").findings if f.rule == "R1"]
    assert {f.tool for f in r1} == {"add_note"}


def test_r1_reports_both_tricks(scan_fixture):
    msgs = " ".join(f.message for f in scan_fixture("poisoned_notes").findings if f.rule == "R1").lower()
    assert "zero-width" in msgs
    assert "html comment" in msgs


def test_exit_code_1_when_r5_fires():
    assert main(["scan", str(FIXTURES / "trifecta_mailer")]) == 1


def test_exit_code_0_when_clean():
    assert main(["scan", str(FIXTURES / "benign_calculator")]) == 0


def test_r1_message_escapes_once(scan_fixture):
    msgs = [f.message for f in scan_fixture("poisoned_notes").findings if f.rule == "R1"]
    assert any("'\\u200b'" in m for m in msgs)          # one backslash, as written in source
    assert not any("\\\\u200b" in m for m in msgs)       # never doubled
