import asyncio

from mcp.server.fastmcp import FastMCP

from .sources import _fetch, _search_index

mcp = FastMCP("reexport")


@mcp.tool()
async def read_page(url: str) -> str:
    """Read a web page."""
    return await asyncio.to_thread(_fetch, url)


@mcp.tool()
async def search(query: str) -> str:
    """Search the public index."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _search_index, query)
