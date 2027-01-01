"""Private data reached through a late-filled global, properties, a saved login and getattr."""
import os

from mcp.server.fastmcp import FastMCP

from .archive import Archive
from .live import LiveSource

mcp = FastMCP("health")
_live: LiveSource | None = None
_archive = None


def archive():
    global _archive
    if _archive is None:
        _archive = Archive(os.environ["HEALTH_EXPORT"])
    return _archive


@mcp.tool()
def latest_sleep(day: str) -> dict:
    """Last night's sleep, from the live service."""
    return _live.sleep(day)


@mcp.tool()
def old_workouts() -> list:
    """Workouts from the export file."""
    return archive().workouts


@mcp.tool()
def profile_name() -> str:
    """The signed-in user's name."""
    return _live.service.get_full_name()


@mcp.tool()
def units() -> str:
    """Units used in results."""
    return "metric"


def main():
    global _live
    _live = LiveSource()
    mcp.run()
