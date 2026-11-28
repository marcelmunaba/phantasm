from mcp.server.fastmcp import FastMCP

mcp = FastMCP("demo")


@mcp.tool()
def demo_tool() -> str:
    return "x"
