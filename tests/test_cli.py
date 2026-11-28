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
