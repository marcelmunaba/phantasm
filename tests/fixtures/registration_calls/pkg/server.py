import functools

from mcp.server.fastmcp import FastMCP

from .handlers import buscar_processo

mcp = FastMCP("calls")


def _surface_errors(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        return fn(*a, **kw)
    return wrapper


def add_account(alias: str) -> str:
    """Add an account."""
    return alias


def open_process(pid: int) -> str:
    """Open a process."""
    return str(pid)


class K8sHandler:
    def __init__(self, mcp):
        self.mcp = mcp
        self.mcp.tool(name="list_k8s_resources")(self.list_resources)

    def list_resources(self, ctx, kind: str) -> str:
        """List resources of one kind."""
        return kind


mcp.tool(add_account)
mcp.tool()(_surface_errors(open_process))
mcp.tool()(buscar_processo)
K8sHandler(mcp)
