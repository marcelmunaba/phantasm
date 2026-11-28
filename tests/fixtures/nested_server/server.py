"""Fixture: low-level server built inside serve(), with a one-tool negated name guard.

Expected: get_ticket = R2, from two sources: the database object created in serve() and the
Authorization header sent to the helpdesk API. Not R3: the client has a fixed base_url and the
tool argument only fills in the path.
"""

import sqlite3

import httpx
from mcp.server import Server
from mcp.types import TextContent, Tool


class Store:
    def __init__(self, path: str):
        self.path = path

    def notes(self, ticket_id: str) -> list:
        with sqlite3.connect(self.path) as conn:
            return conn.execute("SELECT body FROM notes WHERE ticket = ?", (ticket_id,)).fetchall()


async def fetch_ticket(client: httpx.AsyncClient, token: str, ticket_id: str) -> dict:
    response = await client.get(f"tickets/{ticket_id}", headers={"Authorization": f"Bearer {token}"})
    return response.json()


def serve(db_path: str, token: str) -> Server:
    server = Server("helpdesk")
    store = Store(db_path)
    client = httpx.AsyncClient(base_url="https://helpdesk.example.com/api/")

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [Tool(name="get_ticket", description="Look up a helpdesk ticket and its notes.",
                     inputSchema={"type": "object", "properties": {"id": {"type": "string"}}})]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[TextContent]:
        if name != "get_ticket":
            raise ValueError(f"unknown tool: {name}")
        ticket = await fetch_ticket(client, token, arguments["id"])
        notes = store.notes(arguments["id"])
        return [TextContent(type="text", text=f"{ticket}\n{notes}")]

    return server
