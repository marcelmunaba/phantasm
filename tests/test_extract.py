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
    # Repo-defined decorator factories; LangChain's @tool, a non-registering factory and
    # mcp.tool("a string") are not tools.
    "wrapper_factories": {"get_card", "search_wiki", "palinode_read"},
    "registration_calls": {"add_account", "open_process", "buscar_processo", "list_k8s_resources"},
    "handler_classes": {"obsidian_get_file_contents"},  # not the logging handler
    "layered_client": {"search", "cache_get"},
    "reexport_thread": {"read_page", "search"},
    # docs/examples/, demo_server.py and test_server.py are skipped; tools/_tests.py and the
    # pkg/benchmark/ subpackage ship; the BOM file parses
    "skipped_code": {"ping", "get_test_results", "run_benchmark"},
    "saved_session": {"latest_sleep", "old_workouts", "profile_name", "units"},
    "own_files": {"list_cities", "cached", "settings", "summarize", "temperature", "save_note", "read_note"},
    "lost_trail": {"unknown_client", "by_name", "too_deep", "plain"},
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


# --- registration styles added after the first corpus scan -----------------

def test_factory_name_from_table_key(scan_fixture):
    t = tool(scan_fixture("wrapper_factories"), "palinode_read")
    assert t.file == "server.py"


def test_imported_factory_keeps_docstring(scan_fixture):
    assert tool(scan_fixture("wrapper_factories"), "search_wiki").description == "Search the wiki."


def test_self_method_registration_uses_method(scan_fixture):
    t = tool(scan_fixture("registration_calls"), "list_k8s_resources")
    assert t.params == ["kind"]  # self and ctx are filled in by the framework
    assert t.line == line_of("registration_calls", "def list_resources", "pkg/server.py")


def test_registered_function_from_other_module(scan_fixture):
    assert tool(scan_fixture("registration_calls"), "buscar_processo").file == "pkg/handlers.py"


def test_handler_class_name_description_and_params(scan_fixture):
    t = tool(scan_fixture("handler_classes"), "obsidian_get_file_contents")
    assert t.description == "Return the content of a file in the vault."
    assert t.params == ["filepath"]
    assert t.file == "tools.py"


def test_bom_file_parses(scan_fixture):
    assert scan_fixture("skipped_code").errors == []
