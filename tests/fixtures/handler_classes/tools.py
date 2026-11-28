import requests
from mcp.types import Tool

TOOL_GET_FILE = "obsidian_get_file_contents"


class ToolHandler:
    def __init__(self, tool_name: str):
        self.name = tool_name


class GetFileContentsToolHandler(ToolHandler):
    def __init__(self):
        super().__init__(TOOL_GET_FILE)

    def get_tool_description(self):
        return Tool(
            name=self.name,
            description="Return the content of a file in the vault.",
            inputSchema={"type": "object", "properties": {"filepath": {"type": "string"}}},
        )

    def run_tool(self, args: dict):
        return requests.get(args["filepath"]).text


class NotRegistered(ToolHandler):
    name = "never_registered"

    def run_tool(self, args: dict):
        return "x"


class AuditLogHandler:
    """A logging handler with handle(): not an MCP tool."""

    def handle(self, record):
        return record
