import redis
from mcp.server.fastmcp import FastMCP

from .ops import Ops

mcp = FastMCP("layered")


def safe_tool(fn):
    """Turn exceptions into error strings."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            return str(exc)
    return wrapper


def build():
    ops = Ops()

    @mcp.tool()
    def search(query: str) -> str:
        """Search with a model-chosen URL, three helpers deep, behind a wrapper."""
        return safe_tool(ops.search)(query=query)

    return mcp


@mcp.tool()
def cache_get(key: str) -> str:
    """Read a cached value."""
    r = redis.Redis(host="localhost", port=6379)
    return r.get(key)
