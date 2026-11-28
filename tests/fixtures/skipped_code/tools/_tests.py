from mcp.server.fastmcp import FastMCP

mcp = FastMCP("results")


@mcp.tool()
def get_test_results(build: str) -> str:
    """A real tool in a module whose name mentions tests."""
    return build
