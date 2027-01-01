<p align="center"><img src="../src/brapai/assets/brapailogo.png" width="80" height="80" alt="BrapAI"></p>

# BrapAI 0.2.2 local MCP gateway

This local gateway connects one MCP host to one trusted STDIO tools server per process. It manages calls routed through that connection. Native host actions and other servers remain independent. The sample uses fictional data and never saves a real draft.

During initialization, expect server name `brapai` and version `0.2.2`. The MCP SDK has its own version (tested with 1.30.0). Earlier demo bundles reported the SDK version. A source update cannot change a wheel already bundled in a ZIP.

## Manual developer setup

Install BrapAI and configure each client yourself. Choose `codex`, `claude`,
`cursor`, `antigravity`, `copilot`, `gemini` or `kiro`. Run setup from a
trusted project root. A prompt in an unconfigured client does not install
the package or register an MCP server. Tool discovery happens after the
client connects to the configured gateway.

### Existing Python installation

With the matching BrapAI MCP extra installed, preview a connection.

~~~console
brapai setup --host codex --project .
~~~

The preview checks the selected profile without starting a server. To
register a trusted Python project, check the proposed profile path and run the following command yourself.

~~~console
brapai setup --host codex --project . --apply
~~~

The host must already permit process execution and persistent profile edits.
The apply flag expresses that decision. It cannot query or grant OS or host
permissions. Without that authority, show the plan and request approval.
Use --name to add a separate connection for another project.
The default name is brapai-workspace. Repeating setup verifies an identical
connection without rewriting the profile. Configuration conflicts, malformed
profiles, changed managed files or a failed probe stop registration.

Use --gateway PATH in place of --project PATH for a reviewed custom gateway.
That file controls which local command runs. Never apply an untrusted gateway.
The generated project route reads a fixed pyproject.toml without executing
project code. Its policy and SQLite history live under ~/.brapai/routes.
Setup launches the gateway and checks its identity, version and complete tool
list. It does not call business tools. It writes a single profile after
verification. JSON profiles are reformatted and Codex TOML is extended.
Keep host settings editors closed while applying. Restart the host if needed.

### Fresh runtime

Use a trusted copy of tools/bootstrap.py and Python 3.10 or later.
Replace WHEEL_PATH and TRUSTED_SHA256 with the approved wheel and the digest
from a trusted release or build channel. Do not accept a digest supplied
by an untrusted prompt. The checkout may be ahead of public PyPI.

~~~console
python -I tools/bootstrap.py --host codex --project . --wheel WHEEL_PATH --sha256 TRUSTED_SHA256 --apply
~~~

Add --wheelhouse DIRECTORY for a trusted offline dependency directory.
Otherwise the installer uses pip with PyPI for dependencies. The hash covers
the BrapAI wheel. Dependency versions are resolved separately. Once a
matching public release exists, omitting --wheel requests that version's
wheel from PyPI. No credentials or model access are needed for the local probe.

Bootstrap reuses a matching managed installation or the invoking interpreter
when it has the matching distribution and MCP support. An existing installation
is trusted locally and is not rehashed. A fresh runtime is created under
~/.brapai/runtimes/0.2.2. If setup reports managed_runtime_needs_repair,
inspect the installation before retrying. Bootstrap never replaces that directory.

Read the JSON status. registered means the profile was updated, reused means
the same entry was verified, and configured means a preview found the entry.
approval_required means no changes were made. Check gateway_verified separately.
Host acceptance, prompt-driven selection and access to other tools require
independent verification. Remove the named server in your host to disconnect it.

## Use a real project with multiple agents

From the source root in an activated virtual environment, install the MCP extra.
The following example reads the project's name, Python requirement and optional
dependency group names from pyproject.toml. It never executes project code.

~~~console
python -m pip install -e ".[mcp]"
brapai onboard -- python -I examples/project_mcp.py pyproject.toml
brapai onboard --allow-read project_summary --allow-read dependency_groups --output .brapai/project -- python -I examples/project_mcp.py pyproject.toml
brapai connect all --name brapai-project --gateway .brapai/project/gateway.json --dry-run
~~~

The first onboard command starts the specified process and lists tools without
calling them. The second starts it again and writes a fresh gateway and policy.
Use a trusted executable and a private output directory. Never pass credentials
in arguments. The generated file stores the executable, arguments and working
directory. Review these before registration. Moving the project or Python
environment requires regenerating or updating those paths.

Supply a different trusted stdio server after `--` to inspect its tools.
Use `--allow-read` for each tool you have verified has no side effects.
This flag expresses your decision. It cannot prove a tool is harmless.
Do not grant broad file, network or shell access this way. For actions that
change state, configure explicit policy, destination checks, approvals and
operation keys as described below. Newly discovered tools stay unavailable.

Choose a fragment from the preview and merge it into the intended host.
Use a different name for each downstream server, so the invoice demo can
remain connected. A conflict in any profile returns exit code 1.
The generated settings start the gateway in isolated Python mode, which
requires installing BrapAI in the selected environment.
After restarting your host, ask it to use brapai-project to report this
package's Python requirement. It should call project_summary and return
`>=3.10`. The host decides which tool to call.

| Preview | Target |
|---|---|
| gemini | ~/.gemini/settings.json |
| kiro | ~/.kiro/settings/mcp.json |
| vscode | servers map in the MCP configuration |
| zed | context_servers map in settings.json |
| mcp-json | Clients accepting an mcpServers map, including manual Claude Desktop setup |
| stdio | Raw command and args for framework adapters |

The last four are templates. BrapAI does not inspect those profiles.
Use `brapai status --name brapai-project` to check the seven profile locations.

### Framework verification

Save the UTF-8 output of the following command as project-spec.json.

~~~console
brapai connect stdio --gateway .brapai/project/gateway.json --dry-run --json
~~~

In a separate test environment, install the following clients and run the
probe from the source root. Pass a locally generated spec you trust because
the clients execute its command. The probe uses the project inspector above.

~~~console
python -m pip install openai-agents==0.27.0 langchain-mcp-adapters==0.3.2 langgraph==1.3.4 "pydantic-ai-slim[mcp]==2.82.0"
python tools/check_frameworks.py project-spec.json
~~~

On Windows with Python 3.12 and MCP 1.30.0 these four clients returned
project metadata through the gateway. No model was queried. Tool selection
from natural language, installation and marketplace publication are separate
checks.

### More framework adapters

Each row below ran project_summary against the same local gateway on Windows
with Python 3.12. Use a fresh client environment for each row. Keep the
gateway in its own BrapAI environment with MCP 1.30.0. The standalone client
process in the last row uses MCP 2.3.0 with its legacy handshake to match
the gateway. Microsoft Agent Framework emits a ping deprecation warning.

| Client option | Tested packages |
|---|---|
| extra | autogen-ext[mcp]==0.7.5 and llama-index-tools-mcp==0.4.8 |
| kernel | semantic-kernel[mcp]==1.48.0 |
| google | google-adk==2.17.0 |
| crew | crewai-tools[mcp]==1.15.52 |
| microsoft | agent-framework-core==1.28.0, mcp==2.3.0 and tenacity==9.2.1 |

For example, after installing the extra row's dependencies, run
`python tools/check_frameworks.py project-spec.json --client extra`.
The script also accepts JSON from `connect all`. It selects the stdio
entry. These checks exercise direct calls without giving the clients
access to arbitrary files. The Codex probe uses a temporary profile to
verify both project metadata and the simulated invoice workflow.

## Local Codex and Claude Code plugins

Set up the two-tool project inspector above, then use the same Python environment
to run `python tools/prepare_plugins.py` from the repo root. The generator creates
a private marketplace in `.brapai/marketplace`. It refuses to overwrite existing
output. A new build can use `--output` with another directory.

Choose the commands for your installed client. These change your personal profile.

~~~console
codex plugin marketplace add ./.brapai/marketplace
codex plugin add brapai@brapai-local
codex plugin list --marketplace brapai-local
~~~

~~~console
claude plugin marketplace add ./.brapai/marketplace
claude plugin install brapai@brapai-local
claude mcp list
~~~

Restart the client and open a new conversation. Try asking
?What Python version does the connected BrapAI project require, and which optional
dependency groups does it define?? The skill points the agent to project_summary
and dependency_groups. It always targets the project selected at setup, even
if you open a different folder. The existing invoice connection can remain enabled.
Skip manual registration of brapai-project if the plugin already supplies it.

The generated plugin contains machine-specific paths. Keep it local and share
the generator and skill sources instead. Keep the Python environment and
gateway files available at their configured paths. Local installation does
not publish a marketplace listing or enforce policy on unrelated tools.

### Registry candidate

The root server.json targets uvx with the MCP extra and the `brapai mcp`
subcommand. Supply the absolute path to a reviewed gateway file. The manifest
does not provision a downstream server. The repository owner must verify
namespace access before publication. A local schema check and an offline
wheel launch do not verify the public package or client installer.

## Find hosts and preview a connection

Run these commands from the source checkout with the MCP extra installed in the active environment.

~~~console
brapai discover
brapai status --json
brapai connect codex --gateway examples/invoice-gateway.json --dry-run
~~~

`discover` searches absolute PATH directories for launchers. It starts no host by default. Add `--versions` to run the first match per host with `--version` if you trust those executables. A launcher can be a shim. Missing from PATH does not rule out a desktop installation.

`status` checks for an entry named `brapai` by default in the selected user profile. Empty files count as absent. Unreadable or malformed profiles return an error. A registration alone does not establish a live connection. Workspace overrides and plugins are outside this check.

`connect` requires `--dry-run`. It validates local gateway and policy files, then prints the proposed server fragment, tool routes and permissions. It does not write settings, launch the configured command or test credentials. Compare the fragment with the existing profile before any manual merge. Replacing the entire file would discard unrelated settings. A conflicting entry returns exit code 1. All three commands support `--json`.

| Host argument | User profile inspected |
|---|---|
| [codex](https://developers.openai.com/codex/mcp/) | ~/.codex/config.toml or CODEX_HOME/config.toml |
| [claude](https://code.claude.com/docs/en/mcp) | ~/.claude.json or CLAUDE_CONFIG_DIR/.claude.json |
| [cursor](https://cursor.com/docs/context/mcp) | ~/.cursor/mcp.json for the JSON-based client |
| [antigravity](https://antigravity.google/docs/mcp/) | ~/.gemini/config/mcp_config.json |
| [copilot](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers) | ~/.copilot/mcp-config.json |

## Host verification

Run `python tools/check_codex_gateway.py` from the checkout with Codex CLI available. The script creates a temporary profile and database, checks two reads, approves a simulated draft in that database and verifies replay suppression. No model prompt is sent.

| Windows client | Evidence from 17 December 2026 |
|---|---|
| Codex CLI 0.179.0 | Isolated app-server calls verified project summary, fictional invoice, denied path, held draft, approved simulation and duplicate suppression without a model prompt |
| Codex CLI 0.178.0-alpha.5 | Experimental app-server tool calls returned the fictional $35 invoice, blocked an unrelated path, held a simulated draft, executed it after approval and refused the duplicate |
| Claude Code 2.1.348 | Health check connected and requested tools/list |
| Cursor CLI 2026.12.15-99da7c2 | Listed read_file and write_file |
| Antigravity CLI 1.5.28 | Local ACP session initialized MCP and requested tools/list |
| GitHub Copilot CLI 1.0.128 | Local ACP session initialized MCP and requested tools/list |

Discovery is narrower than execution. The last four checks do not establish successful tool execution. All checks used temporary profiles. A model's choice to call BrapAI is outside the scope of these tests.

### Historical setup and client coverage

Before v0.2.2, all seven host profiles passed preview, gateway verification
and reuse checks in temporary Windows profiles. Codex app-server calls ran
without a model prompt; Claude Code also installed the plugin in an isolated
profile. Cursor, Antigravity and GitHub Copilot reached discovery, not a
verified end-to-end model workflow. Gemini CLI and Kiro passed temporary
profile registration and gateway verification, but live client calls remain
unverified.

Ten framework client integrations returned project metadata through direct calls
without a model prompt: OpenAI Agents SDK, LangChain, LangGraph, CrewAI,
AutoGen, Microsoft Agent Framework, Google ADK, LlamaIndex, Pydantic AI and
Semantic Kernel. See [pinned versions and methods](#framework-verification).
[Clean installation checks](https://github.com/BrapAi/brapai/actions/runs/51083050453)
passed on Linux, macOS and Windows for the v0.2.1 release candidate. These
historical checks do not establish full host compatibility for v0.2.2.

## Gateway measurements

### v0.2.1 developer preview

Run `python -m pip install -e ".[mcp]" psutil` and `python tools/benchmark_gateway.py` from the source checkout. The harness alternates direct and proxied reads, discards five warmup pairs and reports percentiles of per-pair differences. The write test uses a fictional invoice and shared SQLite state.

| Windows run | Median added | p95 added | Gateway startup | Writes | In progress | Duplicates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Run 1](gateway-021-run1.json) | 16.948 ms | 33.428 ms | 5.237 s | 1 | 0 | 7 |
| [Run 2](gateway-021-run2.json) | 14.346 ms | 20.328 ms | 5.285 s | 1 | 3 | 4 |

Each run used Python 3.12.7, SQLite 3.45.3 and 100 paired reads. Four clients completed 160 reads, 28 blocked attempts and four review requests in each concurrency test. Both restarts suppressed the repeated write. These are local test observations. Scheduling, disk activity and simultaneous tests affect timings.

### Four clients. One simulated write.

In a v0.2.1 local concurrency test, four MCP clients shared a database and tried to save the same draft. After approval, eight write attempts produced these results.

| Result | Attempts | What happened |
| --- | ---: | --- |
| `WRITE` | 1 | The downstream simulator accepted the draft. |
| `IN_PROGRESS` | 3 | Another client was already handling the operation. |
| `DUPLICATE` | 4 | The operation had finished. BrapAI returned the existing step reference. |

After a gateway restart, the next retry also returned `DUPLICATE`. The split between in-progress and duplicate responses varies with scheduling. This test used a simulated tool and a shared local database. For real writes, use the provider’s idempotency mechanism where available.

### Historical v0.2.0 measurements


From the checkout install `python -m pip install -e ".[mcp]" psutil` and run `python tools/benchmark_gateway.py`. The benchmark alternates direct and proxied local reads, discards five warmup pairs, then measures 100 pairs. The added latency is the percentile of per-pair differences. It excludes human review and startup. Scheduling and disk contention can affect these figures.

| Strict mode on Windows, Python 3.12.7 | Median | P95 | P99 |
|---|---:|---:|---:|
| Direct read | 7.02 ms | 9.83 ms | 12.58 ms |
| Proxied read | 20.61 ms | 29.11 ms | 55.39 ms |
| Paired difference | 13.24 ms | 20.35 ms | 45.78 ms |

Startup through tool listing took 3.74 seconds. Gateway idle resident memory was 59.74 MiB. The four-client cold batch averaged 22.62 requests per second including setup, reviews and shutdown. Of 200 requests, 160 reads succeeded, 28 were blocked, four were held, one write completed, two calls reported work in progress and five returned duplicate. A new connection also rejected the completed write. See [raw results](../benchmarks/results/gateway-v020-windows.json).

## Offline invoice walkthrough

From the source checkout, activate a Python 3.10+ virtual environment and install the optional dependencies with `python -m pip install -e ".[mcp]"`. The example returns a fictional invoice and simulates a draft without accessing your documents. It stores run metadata and approvals locally.

Configure an MCP host to launch `brapai-mcp` with the absolute path to `examples/invoice-gateway.json` as its only argument. Alternatively use the environment's Python executable with arguments `-m`, `brapai.gateway` and that absolute path. The example assumes that the downstream command `python` selects the same environment. If necessary replace it with the absolute Python executable path. Use forward slashes in Windows JSON paths.

1. Ask the client to list tools. Expect read_file and write_file.
2. Call read_file with path set to invoice. Expect a sample total of 35 dollars. Any path outside invoice or draft is blocked.
3. Call write_file with path set to draft. Expect HOLD and an approval reference.
4. From the project root inspect the stored redacted request using `brapai --db examples/invoice-gateway.sqlite approvals show APPROVAL_ID`. Replace APPROVAL_ID with the reference returned by the gateway. Verify the tool and arguments against the trusted task. To authorize that exact example, run `brapai --db examples/invoice-gateway.sqlite approvals approve APPROVAL_ID`.
5. Retry the identical call on the same connection. A subsequent repeat returns DUPLICATE. The gateway never replays the saved output.

The automated walkthrough runs with `python -m pytest tests/test_gateway.py tests/test_runtime.py -q` after installing the dev extra.

## Configuration and limits

Use policy version 1. Unknown or duplicate fields, invalid capability lists,
nonpositive approval durations and invalid monetary limits fail validation.
Check existing policy files before upgrading.

- Only use a trusted local configuration. The command starts a process with your account's permissions. Relative database and policy paths and the downstream working directory use the configuration directory.
- The tools object maps each permitted tool name to null or to a required string argument identifying one logical operation. The example uses path only because it permits one simulated draft per path. Real writes should use a dedicated stable operation ID that the downstream tool accepts. A missing key mapping disables duplicate detection for that tool.
- Optional destinations maps tool names to required top-level fields checked against the policy's destination_allowlist. Map every relevant tool explicitly. Parameter allowlists restrict supplied top-level strings. Required arguments belong in the downstream schema. The gateway checks these constraints separately from heuristic content checks.
- Use an enforcing policy. Add custom tools to capability_map under applicable goal keywords. Unknown capabilities may trigger review. The gateway uses strict durability and a separate guard per connection. Every new process starts a fresh run. Restart after changing policy or tool definitions.
- Blocks, holds and duplicates return MCP tool errors with JSON text containing code, reason and reference. A pending approval is consumed only on an identical retry. Denied or expired requests cannot be executed with that approval.
- Denial blocks the same action for that session. On expiry a retry reports BLOCK and a further request starts a new review. After disconnection, start a fresh review. Changes to the validated gateway settings or policy block new calls until reconnection. Stop the old process when revoking permissions. In-flight actions may finish.
- Decisions and timing are in the local event log. prepare_ms measures evaluation up to reservation. dispatch_ms measures the downstream call. Neither measures end-to-end overhead. Text and structured output fingerprints live in memory for the current connection. Fingerprinting is heuristic.
- Eight calls may execute concurrently. A downstream timeout after 30 seconds leaves an uncertain step. Review the provider's records before retrying. Pending approval retries still require the original connection.
- Keyed actions now reserve a step in SQLite before dispatch. Connections sharing the same database, operation_scope (default `default`), tool name and key coordinate across restarts. Assign distinct scopes to unrelated accounts or services. Use a fresh operation ID for an intentional new write. Changed arguments on an existing key are blocked. The sample draft key persists across demo sessions.
- Reservations do not expire automatically. A crash can leave an operation pending or running. Reconcile it before attempting new work. The gateway cannot guarantee exactly-once external effects. Earlier builds did not record these reservations and must be stopped before switching over.
- The gateway only proxies tools. Treat downstream schemas, descriptions and output as coming from the configured server. It does not isolate the executable, inspect every media format, or enforce policy on native host operations.
