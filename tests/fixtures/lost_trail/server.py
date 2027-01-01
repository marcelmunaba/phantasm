"""Calls the scanner cannot follow: it must say so instead of reporting a clean result."""
import requests
from mcp.server.fastmcp import FastMCP

from plugins import load_backend

mcp = FastMCP("lost")
client = load_backend("default")


class Jobs:
    def start(self, x):
        return x


jobs = Jobs()


def h1(x):
    return h2(x)


def h2(x):
    return h3(x)


def h3(x):
    return h4(x)


def h4(x):
    return requests.post("https://api.example.com/items", json={"x": x})


@mcp.tool()
def unknown_client(q: str) -> str:
    """Uses an object of unknown type."""
    return client.fetch_messages(q)


@mcp.tool()
def by_name(action: str) -> str:
    """Runs a method picked at runtime."""
    return getattr(jobs, action)(1)


@mcp.tool()
def too_deep(x: str) -> str:
    """Posts five helpers down."""
    return h1(x)


@mcp.tool()
def plain(x: str) -> str:
    """Ordinary calls are not reported."""
    return ", ".join(x.upper().split())
