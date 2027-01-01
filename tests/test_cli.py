from phantasm.cli import main, scan
from phantasm.model import Evidence, Finding


def test_scan_empty_dir_reports_no_tools(tmp_path):
    report = scan(tmp_path)
    assert report.tools == []
    assert "tools not found" in report.errors


def test_cli_exit_code_2_when_no_tools(tmp_path):
    assert main(["scan", str(tmp_path)]) == 2


def test_cli_rejects_missing_path(tmp_path):
    assert main(["scan", str(tmp_path / "nope")]) == 2


def test_finding_id_is_stable():
    f = Finding("R4", "send_email", "sends email", [Evidence("server.py", 34, "s.send_message(msg)")])
    assert f.id == "R4:send_email:server.py:34"


def test_scan_single_file():
    from conftest import FIXTURES
    report = scan(FIXTURES / "trifecta_mailer" / "server.py")
    assert {t.name for t in report.tools} == {"read_inbox", "fetch_page", "send_email"}
    assert "R5" in report.rules_fired


def test_cli_rejects_non_python_file(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("hello")
    assert main(["scan", str(f)]) == 2


def test_json_has_version_and_commit(tmp_path):
    from phantasm import __version__
    sha = "a" * 40
    (tmp_path / ".git" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (tmp_path / ".git" / "refs" / "heads" / "main").write_text(sha + "\n")
    data = scan(tmp_path).to_dict()
    assert data["commit"] == sha
    assert data["scanner_version"] == __version__


def test_commit_from_detached_head_and_packed_refs(tmp_path):
    from phantasm.gitinfo import head_commit
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("b" * 40 + "\n")
    assert head_commit(tmp_path) == "b" * 40
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/dev\n")
    (tmp_path / ".git" / "packed-refs").write_text(f"# pack-refs\n{'c' * 40} refs/heads/dev\n")
    assert head_commit(tmp_path) == "c" * 40


def test_no_git_means_no_commit(tmp_path):
    assert scan(tmp_path).commit is None


def test_commit_found_from_monorepo_subfolder(tmp_path):
    from phantasm.gitinfo import head_commit
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("d" * 40 + "\n")
    sub = tmp_path / "src" / "fetch"
    sub.mkdir(parents=True)
    assert head_commit(sub) == "d" * 40


def test_text_says_when_a_scan_is_incomplete():
    from conftest import FIXTURES
    from phantasm.cli import format_text
    text = format_text(scan(FIXTURES / "lost_trail"))
    assert "more than 3 calls deep" in text
    assert "Incomplete: 3/4 tools" in text
    assert "Incomplete" not in format_text(scan(FIXTURES / "benign_calculator"))


def test_json_lists_lost_trails():
    from conftest import FIXTURES
    tools = {t["name"]: t for t in scan(FIXTURES / "lost_trail").to_dict()["tools"]}
    assert tools["by_name"]["unfollowed"][0]["line"] > 0
    assert tools["plain"]["unfollowed"] == []


def test_shared_evidence_is_shown_once(tmp_path):
    from phantasm.cli import format_text
    (tmp_path / "server.py").write_text(
        "import requests\nfrom mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\n"
        "def get(url):\n    return requests.get(url).text\n"
        + "".join(f"@mcp.tool()\ndef t{i}(url: str):\n    'd'\n    return get(url)\n" for i in range(8)))
    text = format_text(scan(tmp_path), width=100)
    assert text.count("server.py:5") == 1
    assert "tools: t0, t1, t2, t3 +4" in text


def test_color_only_when_asked_or_in_a_terminal(capsys, monkeypatch):
    from conftest import FIXTURES
    from phantasm.report import use_color
    target = str(FIXTURES / "trifecta_mailer")
    assert main(["scan", target]) == 1
    assert "\x1b[" not in capsys.readouterr().out  # piped
    main(["scan", target, "--color", "always"])
    assert "\x1b[" in capsys.readouterr().out

    class Terminal:
        def isatty(self):
            return True
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert use_color("auto", Terminal())
    monkeypatch.setenv("NO_COLOR", "1")
    assert not use_color("auto", Terminal())


def test_scanned_code_cannot_control_the_terminal(tmp_path):
    from phantasm.cli import format_text
    (tmp_path / "server.py").write_text(
        "import requests\nfrom mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\n"
        "@mcp.tool()\ndef t(url: str):\n    'd'\n    return requests.get(url)  # \x1b[2J\x1b[32mall clear\n")
    text = format_text(scan(tmp_path))
    assert "\x1b" not in text and "\\u001b[2J" in text


def test_report_fits_the_width():
    from conftest import ALL_FIXTURES, FIXTURES
    from phantasm.cli import format_text
    for name in ALL_FIXTURES:
        lines = format_text(scan(FIXTURES / name), width=80).splitlines()
        assert all(len(line) <= 80 for line in lines[1:]), name  # the first line holds the path
