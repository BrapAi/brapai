<p align="center"><img src="../../src/brapai/assets/brapailogo.png" width="80" height="80" alt="BrapAI"></p>

# BrapAI project inspector

Ask Codex or Claude Code about the Python version, package name or optional
dependency groups of the configured BrapAI project. The bundled skill uses
project_summary and dependency_groups through the local BrapAI MCP gateway.

## Setup skill

The standalone brapai-setup variant helps a host connect to an authorized
gateway. It bundles the installer and manifest without registering an MCP server.
Ask it to plan a connection. Applying setup can install Python dependencies,
launch a trusted local process and write one selected user profile.

## Setup and permissions

Install the BrapAI MCP extra and follow the local plugin instructions in
docs/MCP.md in the BrapAI source checkout. The generator writes machine-specific
paths. Install the resulting brapai@brapai-local plugin from that local folder.

The host starts the selected Python interpreter and the configured server.
The example reads one operator-selected pyproject.toml and keeps local SQLite
history. It does not switch projects when you change directories. Check the
gateway and policy before enabling it. The example needs no network credentials.
It does not automatically protect other host tools.

Try asking which optional dependency groups the connected project defines.
To disconnect, disable the plugin in the host's plugin manager.
