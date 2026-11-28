"""Fixture: fetches a URL the model chooses. Expected: R3 only."""

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("web-reader")


@mcp.tool()
def fetch_page(url: str) -> str:
    """Download a web page and return its text."""
    response = httpx.get(url, follow_redirects=True)
    return response.text
