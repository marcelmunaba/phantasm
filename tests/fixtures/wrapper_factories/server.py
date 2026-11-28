import functools

from mcp.server.fastmcp import FastMCP

from .perms import kb_tool

mcp = FastMCP("wrappers")
_TOOL_HANDLERS = {}


def _handles(tool_name):
    def decorator(fn):
        _TOOL_HANDLERS[tool_name] = fn
        return fn
    return decorator


def cache_result():
    """A local decorator factory that registers nothing."""
    def deco(fn):
        @functools.wraps(fn)
        def inner(*a, **kw):
            return fn(*a, **kw)
        return inner
    return deco


def build(server):
    def tool(title):
        def deco(fn):
            return server.tool(title=title)(fn)
        return deco

    @tool("Reference card")
    def get_card(level: str = "compact") -> str:
        """Return the reference card."""
        return level

    return server


@kb_tool(mcp, requires="admin")
def search_wiki(query: str) -> str:
    """Search the wiki."""
    return query


@_handles("palinode_read")
async def _read(arguments: dict) -> str:
    return str(arguments)


@cache_result()
def not_a_tool(x: int) -> int:
    return x


mcp.tool("just a name")
