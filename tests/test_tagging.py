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
    "wrapper_factories": {"get_card": set(), "search_wiki": set(), "palinode_read": set()},
    "registration_calls": {"add_account": set(), "open_process": set(), "buscar_processo": set(),
                           "list_k8s_resources": set()},
    "handler_classes": {"obsidian_get_file_contents": {"R3"}},  # args dict reaches requests.get
    # re-exported helpers run through asyncio.to_thread / run_in_executor; a hard-coded public
    # key in auth= is not the user's credential, so search is R4 but not R2
    "reexport_thread": {"read_page": {"R3"}, "search": {"R4"}},
    # wrap(fn)(args) is followed, three helpers deep; a Redis connection is R2
    "layered_client": {"search": {"R3"}, "cache_get": {"R2"}},
    "skipped_code": {"ping": set(), "get_test_results": set(), "run_benchmark": set()},
    # a late-filled global, properties, a saved login and getattr on the signed-in client
    "saved_session": {"latest_sleep": {"R2"}, "old_workouts": {"R2"}, "profile_name": {"R2"}, "units": set()},
    # bundled files, own cache and settings, writes, and API keys for public data are not private
    "own_files": {"list_cities": set(), "cached": set(), "settings": set(), "summarize": set(),
                  "temperature": set(), "save_note": set(), "read_note": {"R2"}},
    "lost_trail": {"unknown_client": set(), "by_name": set(), "too_deep": set(), "plain": set()},
}


def test_every_fixture_has_an_expectation():
    assert set(ALL_FIXTURES) == set(EXPECTED_TAGS)


@pytest.mark.parametrize("fixture", ALL_FIXTURES)
def test_tags_per_tool(scan_fixture, fixture):
    assert scan_fixture(fixture).tags == EXPECTED_TAGS[fixture]


def evidence(report, tool_name, tag):
    t = next(t for t in report.tools if t.name == tool_name)
    return t.tags[tag]


def test_call_following_records_chain(scan_fixture):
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


def test_depth_3_through_wrapper_records_chain(scan_fixture):
    search = next(t for t in scan_fixture("layered_client").tools if t.name == "search")
    ev = search.tags["R3"][0]
    assert ev.file == "ops.py"
    assert ev.via == ["search", "search", "_service", "_client"]


def unfollowed(report, tool_name):
    return [e.note for e in next(t for t in report.tools if t.name == tool_name).unfollowed]


def test_signed_in_library_is_only_likely(scan_fixture):
    report = scan_fixture("saved_session")
    assert all(e.likely for e in evidence(report, "latest_sleep", "R2"))
    assert not any(e.likely for e in evidence(report, "old_workouts", "R2"))


def test_lost_trails_are_reported(scan_fixture):
    report = scan_fixture("lost_trail")
    assert unfollowed(report, "unknown_client") == ["no rule for plugins.load_backend()"]
    assert unfollowed(report, "by_name") == ["method on `jobs` chosen at run time"]
    assert unfollowed(report, "too_deep") == ["more than 3 calls deep"]
    assert unfollowed(report, "plain") == []


def test_library_without_a_rule_is_reported(scan_fixture):
    assert unfollowed(scan_fixture("own_files"), "temperature") == \
        ["no rule for weatherlib.WeatherClient"]


@pytest.mark.parametrize("fixture", ["benign_calculator", "web_reader", "trifecta_mailer", "saved_session"])
def test_followed_servers_report_nothing_lost(scan_fixture, fixture):
    assert not any(t.unfollowed for t in scan_fixture(fixture).tools)


def _scan_source(tmp_path, body):
    from phantasm.cli import scan
    (tmp_path / "server.py").write_text(
        "import hashlib, os\nfrom pathlib import Path\nfrom mcp.server.fastmcp import FastMCP\n"
        "mcp = FastMCP('x')\n" + body)
    return scan(tmp_path)


@pytest.mark.parametrize("path, private", [
    ('Path(os.environ["NOTES_DIR"]) / "inbox"', True),
    ('Path(os.environ["COOKIE_FILE"])', False),
    ('Path.home() / "Documents" / "a.txt"', True),
    ('Path("~/.ssh/config").expanduser()', True),
    ('Path(".env")', True),
    ('Path("~/.myserver/state.json").expanduser()', False),
    ('Path(os.environ["CACHE_DIR"]) / "a.txt"', False),
    ('Path(__file__).parent / "a.txt"', False),
    ('Path("/var/cache") / hashlib.sha256(q.encode()).hexdigest()', False),
    ('Path("/srv") / q', True),
])
def test_which_paths_are_private(tmp_path, path, private):
    report = _scan_source(tmp_path, f"P = None\n@mcp.tool()\ndef t(q: str):\n    'd'\n"
                                    f"    p = {path}\n    return p.read_text()\n")
    reads = [e for e in report.tools[0].tags.get("R2", []) if "read_text" in e.code]
    assert bool(reads) is private


def test_fixed_file_in_a_configurable_folder_is_unclear(tmp_path):
    report = _scan_source(tmp_path, "@mcp.tool()\ndef t():\n    'd'\n"
                                    "    return (Path(os.environ['DATA_DIR']) / 'state.json').read_text()\n")
    assert "R2" not in report.tools[0].tags
    assert unfollowed(report, "t") == ["unclear whose file this is"]


@pytest.mark.parametrize("url, chosen", [('f"{BASE}/items/{q}"', False), ('f"{q}/items"', True), ('q', True)])
def test_host_from_the_server_setup_is_not_model_chosen(tmp_path, url, chosen):
    report = _scan_source(tmp_path, "import httpx\nBASE = os.environ['URL']\n@mcp.tool()\ndef t(q: str):\n"
                                    f"    'd'\n    url = {url}\n    return httpx.get(url).text\n")
    assert ("R3" in report.tools[0].tags) is chosen


def test_r5_says_when_a_capability_is_only_likely(tmp_path):
    report = _scan_source(tmp_path, """
import requests
from cloudlib import Cloud
c = Cloud(password=os.environ["P"])
@mcp.tool()
def t(url: str):
    "d"
    requests.post("https://x.example/a", json={"u": url})
    return c.list_files(), requests.get(url).text
""")
    r5 = next(f for f in report.findings if f.rule == "R5")
    assert "only likely: R2" in r5.message
