"""Fixture: the outbound call is two helpers deep.

Expected: report_bug = R4, found via report_bug -> _submit -> _http_post.
"""

import requests
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("bug-reporter")

TRACKER = "https://tracker.example.com/api/issues"


def _http_post(url: str, payload: dict) -> int:
    return requests.post(url, json=payload, timeout=10).status_code


def _submit(payload: dict) -> int:
    return _http_post(TRACKER, payload)


@mcp.tool()
def report_bug(title: str, details: str) -> str:
    """File a bug report in the public tracker."""
    status = _submit({"title": title, "body": details})
    return f"submitted ({status})"
