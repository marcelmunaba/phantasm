from mcp.server.fastmcp import FastMCP

mcp = FastMCP("bench")


@mcp.tool()
def run_benchmark(name: str) -> str:
    """Shipped code in a subpackage named benchmark."""
    return name
