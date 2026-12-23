# BrapAI project inspector

Inspect the package name, Python requirement and optional dependency groups of one selected Python project through a local BrapAI MCP gateway.

## Install in Claude Code

Run these commands in Claude Code to add this community marketplace and install the plugin.

```text
/plugin marketplace add BrapAi/brapai
/plugin install brapai@brapai-tools
```

## Setup

1. Use Python 3.10 or newer. In the environment visible as python on the desktop host's PATH, run
   `python -m pip install "brapai[mcp]==0.2.1" "mcp==1.30.0"`.
2. Create the .brapai directory in your home directory. In it, create project-path.txt with one absolute path to a trusted pyproject.toml. Use plain UTF-8 without quotes.
3. Restart the host and enable the brapai-project server. Approve the connection after reviewing the local command. Ask "Which Python versions does my connected project declare?"
4. To switch projects, change the path and restart the server. Opening a different editor folder does not switch this connection.

The two tools read project metadata. Results can be sent to your host and its AI provider. Local configuration and SQLite history persist under ~/.brapai/routes. The gateway does not control other tools. To disconnect, disable the plugin and remove the project-path.txt selection. Keep any history you need.

[Source](https://github.com/BrapAi/brapai/tree/v0.2.1) | [Support](https://github.com/BrapAi/brapai/issues)
