"""Read package metadata from one operator-selected pyproject.toml."""

import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

READ = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, openWorldHint=False, idempotentHint=True
)

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

server = FastMCP("project-inspector")


@server.tool(annotations=READ)
def project_summary() -> dict[str, str]:
    """Report the configured project's package name and Python requirement."""
    return {
        "package": project["name"],
        "python": project.get("requires-python", "unspecified"),
    }


@server.tool(annotations=READ)
def dependency_groups() -> list[str]:
    """List optional dependency group names without exposing dependency URLs."""
    return sorted(project.get("optional-dependencies", {}))


project: dict[str, Any] = {}


def main() -> None:
    global project
    with Path(sys.argv[1]).open("rb") as handle:
        project = tomllib.load(handle)["project"]
    server.run()


if __name__ == "__main__":
    main()
