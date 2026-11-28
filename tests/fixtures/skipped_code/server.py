from mcp.server.fastmcp import FastMCP

mcp = FastMCP("bom")


@mcp.tool()
def ping() -> str:
    """Reply pong. This file starts with a UTF-8 byte-order mark."""
    return "pong"
