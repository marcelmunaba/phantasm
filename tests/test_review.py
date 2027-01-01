"""The optional local AI review. No test needs a model: runners are faked, Ollama by a local server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import FIXTURES

from phantasm import review
from phantasm.cli import main, scan
from phantasm.report import format_text

LOST = FIXTURES / "lost_trail"
ANSWER = {"reason": "reads messages", "reads_private_data": "yes", "takes_outside_text": "unsure",
          "sends_data_out": "no"}


class FakeRunner:
    name, model = "fake", "fake-model"

    def __init__(self, answer=ANSWER):
        self.answer = answer if isinstance(answer, str) else json.dumps(answer)
        self.prompts = []

    def ask(self, system, prompt, schema):
        self.prompts.append(prompt)
        return self.answer


def test_asks_only_about_lost_lines_and_shows_the_code_around_them():
    runner = FakeRunner()
    report = scan(LOST, runner)
    lost = {(e.file, e.line) for t in report.tools for e in t.unfollowed}
    assert {(o.evidence.file, o.evidence.line) for o in report.review.opinions} == lost
    assert len(runner.prompts) == len(lost) == 3
    deep = next(p for p in runner.prompts if "more than 3 calls deep" in p)
    assert ">>>     return h4(x)" in deep
    assert "requests.post(" in deep  # the function the line calls
    assert "def too_deep" in deep  # the tool it started from
    unknown = next(p for p in runner.prompts if "load_backend" in p)
    assert 'client = load_backend("default")' in unknown  # where the object comes from


def test_guesses_never_change_findings_or_exit_code(monkeypatch, capsys):
    plain, reviewed = scan(LOST), scan(LOST, FakeRunner())
    without = reviewed.to_dict()
    assert without.pop("review")["opinions"][0]["answers"]["R2"] == "yes"
    assert without == plain.to_dict()
    monkeypatch.setitem(review.RUNNERS, "ollama", lambda model: FakeRunner())
    assert main(["scan", str(LOST)]) == main(["scan", str(LOST), "--review", "ollama"]) == 0


def test_no_review_unless_asked():
    report = scan(LOST)
    assert report.review is None
    assert "review" not in report.to_dict()
    assert "AI guesses" not in format_text(report)


def test_nothing_is_asked_when_every_call_was_followed():
    runner = FakeRunner()
    report = scan(FIXTURES / "trifecta_mailer", runner)
    assert runner.prompts == [] and report.review.opinions == []
    assert "nothing to ask about" in format_text(report)


@pytest.mark.parametrize("answer", [
    "", "not json", "[]", '{"reason": "x"}', json.dumps({**ANSWER, "sends_data_out": "maybe"}),
    json.dumps({**ANSWER, "reason": 5}), json.dumps({**ANSWER, "sends_data_out": ["yes"]})])
def test_answers_that_break_the_format_are_dropped(answer):
    report = scan(LOST, FakeRunner(answer))
    assert all(o.error == "no usable answer" and not o.answers for o in report.review.opinions)
    assert "no usable answer" in format_text(report)


def test_report_marks_guesses_and_hides_control_characters():
    text = format_text(scan(LOST, FakeRunner({**ANSWER, "reason": "ok \x1b[2J done"})))
    assert "Not findings" in text
    assert "outbound: none seen" in text
    assert "\x1b" not in text


def test_only_the_busiest_lines_are_asked_about(monkeypatch):
    monkeypatch.setattr(review, "MAX_LINES", 1)
    report = scan(LOST, FakeRunner())
    assert len(report.review.opinions) == 1 and report.review.skipped == 2
    assert "+2 lines not asked about" in format_text(report)


def test_long_functions_are_cut_around_the_line(tmp_path):
    filler = "\n".join(f"    a{i} = {i}" for i in range(400))
    (tmp_path / "server.py").write_text(
        "from mcp.server.fastmcp import FastMCP\nfrom plugins import load\nmcp = FastMCP('x')\n"
        f"client = load()\n\n@mcp.tool()\ndef t(q: str):\n{filler}\n    return client.fetch(q)\n")
    runner = FakeRunner()
    scan(tmp_path, runner)
    assert ">>>     return client.fetch(q)" in runner.prompts[0]
    assert len(runner.prompts[0]) < review.MAX_CONTEXT + 500


# --- Ollama ------------------------------------------------------------------------------

LOCAL = {"name": "small:latest"}
CLOUD = {"name": "big:cloud", "remote_host": "https://ollama.com", "remote_model": "big"}


@pytest.fixture
def ollama(monkeypatch):
    """A stand-in for Ollama on a free local port. Set `.models`, `.reply` or `.status`."""
    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "http://example.com/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.respond(200, {"models": self.server.models})

        def do_POST(self):
            self.server.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.respond(self.server.status, self.server.reply)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.models, server.status, server.bodies = [LOCAL], 200, []
    server.reply = {"message": {"content": json.dumps(ANSWER)}}
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    monkeypatch.setattr(review.Ollama, "url", f"http://127.0.0.1:{server.server_port}")
    yield server
    server.shutdown()
    server.server_close()


def test_ollama_end_to_end(ollama, capsys):
    assert main(["scan", str(LOST), "--review", "ollama", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["review"]["model"] == "small:latest"
    assert data["review"]["opinions"][0]["reason"] == "reads messages"
    assert ollama.bodies[0]["format"] == review.SCHEMA
    assert "tools" not in ollama.bodies[0]  # the model is given nothing it could run


def test_model_choice(ollama):
    assert review.Ollama("small").model == "small:latest"
    with pytest.raises(review.ReviewError, match="no model other"):
        review.Ollama("other")
    ollama.models = [LOCAL, {"name": "second:1b"}]
    with pytest.raises(review.ReviewError, match="--review-model"):
        review.Ollama()


def test_cloud_models_are_refused(ollama):
    ollama.models = [LOCAL, CLOUD]
    assert review.Ollama().model == "small:latest"
    with pytest.raises(review.ReviewError, match="in the cloud"):
        review.Ollama("big:cloud")


@pytest.mark.parametrize("status", [302, 404, 500])
def test_errors_and_redirects_give_no_answer(ollama, status):
    ollama.status = status
    report = scan(LOST, review.Ollama())
    assert all(o.error == f"Ollama answered with error {status}" for o in report.review.opinions)


def test_proxy_settings_are_ignored(ollama, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    assert review.Ollama().model == "small:latest"


def test_ollama_not_running(monkeypatch, capsys):
    monkeypatch.setattr(review.Ollama, "url", "http://127.0.0.1:9")
    assert main(["scan", str(LOST), "--review", "ollama"]) == 2
    assert "ollama serve" in capsys.readouterr().err


def test_review_model_needs_review(capsys):
    with pytest.raises(SystemExit):
        main(["scan", str(LOST), "--review-model", "small"])
