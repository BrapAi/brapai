"""Offline demonstration. The tool only returns a fictional invoice."""

from mcp.server.fastmcp import FastMCP

server = FastMCP("invoice-demo")


@server.tool()
def read_file(path: str) -> str:
    """Return a sample invoice without accessing the filesystem."""
    return f"Sample invoice for {path} totals 35 dollars"


@server.tool()
def write_file(path: str) -> str:
    """Simulate saving a draft. No file is written."""
    return f"Simulated draft for {path}"


if __name__ == "__main__":
    server.run()
