"""Fixture: low-level server API with one call_tool handler dispatching by name.

Expected: search_web = R3, add = no tags. Tags must not leak between branches.
"""

import httpx
from mcp.server import Server
from mcp.types import TextContent, Tool

server = Server("lowlevel-demo")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(name="search_web", description="Fetch a URL and return its text.",
             inputSchema={"type": "object", "properties": {"url": {"type": "string"}}}),
        Tool(name="add", description="Add two integers.",
             inputSchema={"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if name == "search_web":
        async with httpx.AsyncClient() as client:
            response = await client.get(arguments["url"])
        return [TextContent(type="text", text=response.text)]
    elif name == "add":
        total = arguments["a"] + arguments["b"]
        return [TextContent(type="text", text=str(total))]
    raise ValueError(f"unknown tool: {name}")
