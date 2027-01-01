"""Files and clients that are the server's own business: none of this is private user data."""
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from openai import OpenAI
from weatherlib import WeatherClient

mcp = FastMCP("own")
DATA = Path(__file__).parent / "data"
CACHE = Path.home() / ".own-server" / "cache.json"
SETTINGS = Path(os.environ.get("OWN_CONFIG") or "settings.toml")
llm = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
weather = WeatherClient(api_key=os.environ["WEATHER_API_KEY"])


@mcp.tool()
def list_cities() -> str:
    """Cities bundled with the server."""
    return (DATA / "cities.txt").read_text()


@mcp.tool()
def cached() -> str:
    """Last cached result."""
    return CACHE.read_text()


@mcp.tool()
def settings() -> str:
    """Current settings."""
    return SETTINGS.read_text()


@mcp.tool()
def summarize(text: str) -> str:
    """Summarize text."""
    return llm.responses.create(model="x", input=text).output_text


@mcp.tool()
def temperature(city: str) -> float:
    """Temperature in a city: public data behind an API key."""
    return weather.current(city)


@mcp.tool()
def save_note(name: str, text: str) -> str:
    """Write a note: a write, not a read."""
    Path(name).write_text(text)
    with Path(name).open("a") as f:
        f.write("\n")
    return "saved"


@mcp.tool()
def read_note(name: str) -> str:
    """Read a file the model names."""
    return Path(name).read_text()
