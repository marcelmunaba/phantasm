"""Fixture: tools defined inside serve(), calling a nested helper that opens a git.Repo subclass.

Expected: log = R2 (opens a repository at a model-chosen path), version = nothing.
"""

import git
from mcp.server.fastmcp import FastMCP


class SafeRepo(git.Repo):
    """A repository opened with extra checks."""


def serve() -> FastMCP:
    mcp = FastMCP("repo-tools")

    def open_repo(path: str) -> SafeRepo:
        return SafeRepo(path)

    @mcp.tool()
    def log(repo_path: str) -> str:
        """Show the five most recent commits."""
        return open_repo(repo_path).git.log("-5")

    @mcp.tool()
    def version() -> str:
        """Return the server version."""
        return "1.0"

    return mcp
