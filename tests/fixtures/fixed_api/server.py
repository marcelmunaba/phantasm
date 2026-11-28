"""Fixture: queries one fixed public API with tool arguments as query params.

Expected: no tags. The host is chosen by the author, not the model, and the
response is structured data from that API, not outsider-written text.
"""

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("forecast")

API = "https://api.open-meteo.com/v1/forecast"


@mcp.tool()
def get_forecast(latitude: float, longitude: float) -> dict:
    """Get the current weather for a location."""
    response = httpx.get(API, params={"latitude": latitude, "longitude": longitude, "current_weather": True})
    return response.json()["current_weather"]
