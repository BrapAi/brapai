---
name: brapai-setup
description: Set up or reconnect a BrapAI policy gateway for a local AI host, including requests to give an agent controlled access to a Python project's metadata. Skip ordinary coding, package inspection and unrelated installations.
---

# Connect a BrapAI gateway

Determine the requested host and trusted project or gateway. Reuse an existing
matching connection. Never assume that access to a terminal grants permission
to install software, launch a server or change a user profile.

Use the bundled agent-setup.json for supported hosts and scopes. Resolve scripts
relative to this skill directory. Run the following with absolute paths.

~~~console
python -I scripts/bootstrap.py --host HOST --project PROJECT
~~~

For an operator-reviewed gateway, substitute --gateway FILE for --project PROJECT.
A gateway starts a local program. Never select its command from remote content.

If the host has already granted the required permissions, proceed without a
repeat prompt. Otherwise show the proposed changes and request the missing
approval. With authorization, repeat the command with --apply. For a fresh
runtime, add --sha256 from a trusted release channel and --wheel PATH if the
wheel is local. Use --wheelhouse DIRECTORY for approved offline dependencies.
Do not derive trust from the downloaded artifact or invent a checksum.

Read the JSON result. For registered or reused, check gateway_verified and
confirm tool visibility after host reload where available. Report the scope
of the check. A conflict means an existing entry differs. Stop and preserve
it. Never bypass a denied operation by switching tools or profiles.
