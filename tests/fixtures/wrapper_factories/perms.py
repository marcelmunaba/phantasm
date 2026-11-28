def kb_tool(mcp, *, requires=None, **kwargs):
    """Replacement for @mcp.tool() that records a permission."""
    def decorator(fn):
        fn.requires = requires
        return mcp.tool(**kwargs)(fn)
    return decorator
