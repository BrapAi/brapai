"""Shared offline branding for reports and MCP clients."""

from base64 import b64encode
from functools import lru_cache
from importlib.resources import files


@lru_cache(maxsize=1)
def logo_uri() -> str:
    png = files("brapai").joinpath("assets").joinpath("brapailogo.png").read_bytes()
    return "data:image/png;base64," + b64encode(png).decode("ascii")
