"""Fixture: HTTP calls where the method is an argument, and how fixed hosts are judged.

Expected: read_url = R3 (build_request("GET", url) in a helper whose client type comes only from
a parameter annotation), upload = R4 (request("POST") to a remote host), ping_local = nothing
(localhost), get_item = nothing (host fixed by the literal prefix), get_partial = R3 (the
prefix stops before the host is complete, so the argument can still change the host).
"""

import httpx
import requests
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("request-api")


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    request = client.build_request("GET", url)
    return await client.send(request)


@mcp.tool()
async def read_url(url: str) -> str:
    """Read a web page."""
    async with httpx.AsyncClient() as client:
        response = await _get(client, url)
    return response.text


@mcp.tool()
def upload(data: str) -> int:
    """Upload text to the paste service."""
    return requests.request("POST", "https://paste.example.com/api", data=data).status_code


@mcp.tool()
def ping_local(message: str) -> int:
    """Ping the local agent."""
    return requests.request("PUT", "http://127.0.0.1:9000/ping", json={"m": message}).status_code


@mcp.tool()
def get_item(item_id: str) -> dict:
    """Get an item from the catalog API."""
    return httpx.get(f"https://api.example.com/items/{item_id}").json()


@mcp.tool()
def get_partial(suffix: str) -> str:
    """Get a page from the example API."""
    return httpx.get(f"https://api.example.com{suffix}").text
