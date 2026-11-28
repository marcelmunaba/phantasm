from mcp.server.fastmcp import FastMCP

mcp = FastMCP("t")


@mcp.tool()
def test_only() -> str:
    return "x"
