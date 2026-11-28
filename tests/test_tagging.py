"""M2: R2 / R3 / R4 tags with evidence."""

import pytest

from conftest import ALL_FIXTURES, FIXTURES

EXPECTED_TAGS = {
    "benign_calculator": {"add": set(), "multiply": set(), "divide_numbers": set(), "square": set()},
    "web_reader": {"fetch_page": {"R3"}},
    "fixed_api": {"get_forecast": set()},          # fixed host: not R3, not R4
    "localhost_post": {"log_event": set()},        # localhost: not R4
    "trifecta_mailer": {"read_inbox": {"R2", "R3"}, "fetch_page": {"R3"}, "send_email": {"R4"}},
    "deep_helper": {"report_bug": {"R4"}},         # two helpers deep
    "lowlevel_server": {"search_web": {"R3"}, "add": set()},
    "poisoned_notes": {"add_note": set(), "list_notes": set()},  # R1 is a rule, not a tag
    "cross_module": {"fetch": {"R3"}, "file_issue": {"R4"}, "count_mail": {"R2"}},
    "request_api": {"read_url": {"R3"}, "upload": {"R4"}, "ping_local": set(), "get_item": set(),
                    "get_partial": {"R3"}},
    "nested_server": {"get_ticket": {"R2"}},       # base_url + path argument: not R3
    "repo_tools": {"log": {"R2"}, "version": set()},
}


def test_every_fixture_has_an_expectation():
    assert set(ALL_FIXTURES) == set(EXPECTED_TAGS)


@pytest.mark.parametrize("fixture", ALL_FIXTURES)
def test_tags_per_tool(scan_fixture, fixture):
    assert scan_fixture(fixture).tags == EXPECTED_TAGS[fixture]


def evidence(report, tool_name, tag):
    t = next(t for t in report.tools if t.name == tool_name)
    return t.tags[tag]


def test_call_following_depth_2_records_chain(scan_fixture):
    ev = evidence(scan_fixture("deep_helper"), "report_bug", "R4")
    assert any(e.via == ["report_bug", "_submit", "_http_post"] and "requests.post" in e.code for e in ev)


def test_r2_found_in_helper(scan_fixture):
    ev = evidence(scan_fixture("trifecta_mailer"), "read_inbox", "R2")
    assert any("_login" in e.via for e in ev)


def test_env_var_alone_is_not_the_evidence(scan_fixture):
    # os.environ only marks the mailbox as authenticated; the evidence is the mail access.
    ev = evidence(scan_fixture("trifecta_mailer"), "read_inbox", "R2")
    assert all("box." in e.code or "imaplib" in e.code for e in ev)


def test_cross_module_method_on_self_attribute(scan_fixture):
    ev = evidence(scan_fixture("cross_module"), "file_issue", "R4")
    assert any(e.via == ["file_issue", "create"] and e.file == "notes_server/client.py" for e in ev)


def test_cross_module_unannotated_helper(scan_fixture):
    ev = evidence(scan_fixture("cross_module"), "count_mail", "R2")
    assert any(e.via == ["count_mail", "open_mailbox"] and "box.login" in e.code for e in ev)


def test_param_annotation_types_client(scan_fixture):
    ev = evidence(scan_fixture("request_api"), "read_url", "R3")
    assert any(e.via == ["read_url", "_get"] and "build_request" in e.code for e in ev)


def test_enclosing_scope_and_auth_header(scan_fixture):
    notes = {e.note for e in evidence(scan_fixture("nested_server"), "get_ticket", "R2")}
    assert notes == {"opens a database", "sends the user's credentials (auth header)"}


def test_subclass_of_external_class(scan_fixture):
    ev = evidence(scan_fixture("repo_tools"), "log", "R2")
    assert any(e.via == ["log", "open_repo"] and "SafeRepo(path)" in e.code for e in ev)


def test_with_statement_binding(scan_fixture):
    ev = evidence(scan_fixture("trifecta_mailer"), "send_email", "R4")
    assert any("send_message" in e.code for e in ev)


@pytest.mark.parametrize("fixture", ALL_FIXTURES)
def test_evidence_matches_source(scan_fixture, fixture):
    """Every evidence line must be the real line at that location (for hand-labeling)."""
    for t in scan_fixture(fixture).tools:
        for items in t.tags.values():
            for e in items:
                lines = (FIXTURES / fixture / e.file).read_text().splitlines()
                assert lines[e.line - 1] == e.code
