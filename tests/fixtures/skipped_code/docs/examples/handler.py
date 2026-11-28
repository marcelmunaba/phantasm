from mcp.server.fastmcp import FastMCP

mcp = FastMCP("docs")


@mcp.tool()
def doc_tool() -> str:
    return "x"
