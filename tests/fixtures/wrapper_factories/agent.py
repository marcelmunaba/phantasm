from langchain.tools import tool


@tool
def summarize(text: str) -> str:
    """A LangChain tool, not an MCP tool."""
    return text
