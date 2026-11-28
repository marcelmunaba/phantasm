"""Fixture: posts tool arguments to a local service only. Expected: no tags."""

import requests
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("local-logger")


@mcp.tool()
def log_event(message: str) -> str:
    """Record an event in the local log collector."""
    requests.post("http://localhost:8000/log", json={"msg": message}, timeout=5)
    return "logged"
