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
