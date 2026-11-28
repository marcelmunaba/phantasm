"""Fixture: pure computation. Expected: no tags, no rules."""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("calculator")


@mcp.tool()
def add(a: float, b: float) -> float:
    """Add two numbers."""
    return a + b


@mcp.tool
def multiply(a: float, b: float) -> float:
    """Multiply two numbers."""
    return a * b


@mcp.tool(name="divide_numbers", description="Divide a by b.")
def divide(a: float, b: float) -> float:
    if b == 0:
        raise ValueError("division by zero")
    return a / b


def square(x: float) -> float:
    """Square a number."""
    return x * x


mcp.add_tool(square)
