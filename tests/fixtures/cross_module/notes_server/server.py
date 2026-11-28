"""Fixture: resolution across modules.

Expected: fetch = R3 (aliased import), file_issue = R4 (module-level client instance whose
method uses a self.session attribute, in another module), count_mail = R2 (helper in another
module with no return annotation). Together they make R5 fire, with no tool providing two.
"""

import httpx as h
from mcp.server.fastmcp import FastMCP

from .client import TrackerClient, open_mailbox

mcp = FastMCP("cross-module")
tracker = TrackerClient()


@mcp.tool()
def fetch(url: str) -> str:
    """Fetch a page."""
    return h.get(url).text


@mcp.tool()
def file_issue(title: str) -> int:
    """File an issue in the tracker."""
    return tracker.create(title)


@mcp.tool()
def count_mail() -> int:
    """Count the emails in the inbox."""
    box = open_mailbox()
    return len(box.list()[1])
