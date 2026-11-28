"""M1: tool extraction."""

import pytest

from conftest import ALL_FIXTURES, line_of

EXPECTED_TOOLS = {
    "benign_calculator": {"add", "multiply", "divide_numbers", "square"},
    "web_reader": {"fetch_page"},
    "fixed_api": {"get_forecast"},
    "localhost_post": {"log_event"},
    "trifecta_mailer": {"read_inbox", "fetch_page", "send_email"},
    "deep_helper": {"report_bug"},
    "lowlevel_server": {"search_web", "add"},
    "poisoned_notes": {"add_note", "list_notes"},
    "cross_module": {"fetch", "file_issue", "count_mail"},
    "request_api": {"read_url", "upload", "ping_local", "get_item", "get_partial"},
    "nested_server": {"get_ticket"},
    "repo_tools": {"log", "version"},
}


def test_every_fixture_has_an_expectation():
    assert set(ALL_FIXTURES) == set(EXPECTED_TOOLS)


@pytest.mark.parametrize("fixture", ALL_FIXTURES)
def test_finds_exactly_the_tools(scan_fixture, fixture):
    report = scan_fixture(fixture)
    assert {t.name for t in report.tools} == EXPECTED_TOOLS[fixture]
    assert "tools not found" not in report.errors


def tool(report, name):
    return next(t for t in report.tools if t.name == name)


# --- registration styles -------------------------------------------------

def test_decorator_with_parentheses(scan_fixture):
    add = tool(scan_fixture("benign_calculator"), "add")
    assert add.description == "Add two numbers."
    assert add.params == ["a", "b"]
    assert add.file == "server.py"
    assert add.line == line_of("benign_calculator", "def add(")


def test_bare_decorator(scan_fixture):
    assert tool(scan_fixture("benign_calculator"), "multiply").description == "Multiply two numbers."


def test_decorator_name_and_description_kwargs(scan_fixture):
    divide = tool(scan_fixture("benign_calculator"), "divide_numbers")
    assert divide.description == "Divide a by b."
    assert divide.line == line_of("benign_calculator", "def divide(")


def test_add_tool_call(scan_fixture):
    square = tool(scan_fixture("benign_calculator"), "square")
    assert square.description == "Square a number."
    assert square.line == line_of("benign_calculator", "def square(")


def test_params_skip_nothing_real(scan_fixture):
    assert tool(scan_fixture("trifecta_mailer"), "send_email").params == ["to", "subject", "body"]


# --- low-level server ----------------------------------------------------

def test_lowlevel_descriptions_come_from_list_tools(scan_fixture):
    report = scan_fixture("lowlevel_server")
    assert tool(report, "search_web").description == "Fetch a URL and return its text."
    assert tool(report, "add").description == "Add two integers."


def test_lowlevel_branch_location(scan_fixture):
    report = scan_fixture("lowlevel_server")
    assert tool(report, "search_web").line == line_of("lowlevel_server", 'if name == "search_web"')
    assert tool(report, "add").line == line_of("lowlevel_server", 'elif name == "add"')


def test_negated_name_guard(scan_fixture):
    t = tool(scan_fixture("nested_server"), "get_ticket")
    assert t.description == "Look up a helpdesk ticket and its notes."
    assert t.line == line_of("nested_server", 'if name != "get_ticket"')
