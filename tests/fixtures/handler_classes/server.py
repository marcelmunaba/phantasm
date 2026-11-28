from mcp.server import Server

from . import tools

app = Server("handlers")
tool_handlers = {}


def add_tool_handler(handler):
    tool_handlers[handler.name] = handler


add_tool_handler(tools.GetFileContentsToolHandler())


class _Logger:
    def addHandler(self, handler):
        self.handler = handler


_Logger().addHandler(tools.AuditLogHandler())
