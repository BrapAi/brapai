# BrapAI for Cursor

Check the package name, declared Python version and optional dependency groups through a manually configured BrapAI MCP connection.

This skill uses the existing `brapai-project` connection. It does not install a server or change your profile.

## Manual setup

In a trusted Python project with a pyproject.toml file and an active Python 3.10+ virtual environment, run

```sh
python -m pip install "brapai[mcp]==0.2.1"
brapai setup --host cursor --name brapai-project --project .
```

Review the project and profile paths. If you want to register this connection, run

```sh
brapai setup --host cursor --name brapai-project --project . --apply
```

Restart Cursor and enable the server. Ask "Which Python versions does my connected BrapAI project declare?" or "List the optional dependency groups in the connected BrapAI project."

The server reads the selected pyproject.toml even when you switch editor folders. Results can be shared with the host and model provider. BrapAI keeps local SQLite history under ~/.brapai/routes. Other tools remain outside this connection. To disconnect, disable the skill and remove brapai-project in Cursor MCP settings.

[Documentation](https://github.com/BrapAi/brapai/blob/main/docs/MCP.md) | [Support](https://github.com/BrapAi/brapai/issues)
