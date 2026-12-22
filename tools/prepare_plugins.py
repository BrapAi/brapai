"""Create a machine-local Codex and Claude Code marketplace for project inspection or setup."""

import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2)
        handle.write("\n")


def prepare(gateway, output, setup_only=False):
    connection = None
    if not setup_only:
        from brapai.onboarding import preview

        connection = preview("mcp-json", gateway, None, "brapai-project")
        if set(connection["routes"]) != {"project_summary", "dependency_groups"}:
            raise ValueError("Provide the two-tool project inspector gateway")
    output.mkdir(parents=True, mode=0o700)
    name = "brapai-setup" if setup_only else "brapai"
    plugin = output / "plugins" / name
    skill = Path("skills") / name
    for file in ("SKILL.md", "agents/openai.yaml"):
        dest = plugin / skill / file
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "plugins/brapai" / skill / file, dest)
    shutil.copyfile(ROOT / "LICENSE", plugin / "LICENSE")
    icon = "./assets/brapailogo.png"
    (plugin / "assets").mkdir()
    shutil.copyfile(ROOT / "src/brapai" / icon, plugin / icon)
    readme = (ROOT / "plugins/brapai/README.md").read_text(encoding="utf-8")
    (plugin / "README.md").write_text(
        readme.replace("../../src/brapai/assets/", "./assets/"), encoding="utf-8"
    )
    if connection:
        write_json(plugin / ".mcp.json", json.loads(connection["fragment"]))
        description = "Inspect the connected Python project through BrapAI."
        prompt = "What Python version does the connected BrapAI project require?"
    else:
        scripts = plugin / skill / "scripts"
        scripts.mkdir()
        shutil.copyfile(ROOT / "tools/bootstrap.py", scripts / "bootstrap.py")
        shutil.copyfile(ROOT / "agent-setup.json", plugin / skill / "agent-setup.json")
        description = "Preview manual BrapAI setup for one Python project."
        prompt = "Preview manual BrapAI setup for this Python project."
    version = json.loads((ROOT / "agent-setup.json").read_bytes())["version"]
    common = {"name": name, "version": version, "description": description}
    write_json(
        plugin / ".claude-plugin/plugin.json",
        {**common, "icon": icon, "author": {"name": "BrapAI"}},
    )
    write_json(
        plugin / ".codex-plugin/plugin.json",
        {
            **common,
            "skills": "./skills/",
            **({"mcpServers": "./.mcp.json"} if connection else {}),
            "requires_local_executor": True,
            "interface": {
                "displayName": "BrapAI Setup" if setup_only else "BrapAI",
                "shortDescription": description,
                "logo": icon,
                "composerIcon": icon,
                "defaultPrompt": [prompt],
            },
        },
    )
    marketplace = "brapai-setup-local" if setup_only else "brapai-local"
    write_json(
        output / ".claude-plugin/marketplace.json",
        {
            "name": marketplace,
            "owner": {"name": "BrapAI"},
            "metadata": {"description": description},
            "plugins": [{**common, "source": f"./plugins/{name}"}],
        },
    )
    write_json(
        output / ".agents/plugins/marketplace.json",
        {
            "name": marketplace,
            "interface": {"displayName": "BrapAI Local"},
            "plugins": [
                {
                    "name": name,
                    "source": {"source": "local", "path": f"./plugins/{name}"},
                    "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                    "category": "Developer Tools",
                }
            ],
        },
    )
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", type=Path, default=ROOT / ".brapai/project/gateway.json")
    parser.add_argument("--output", type=Path, default=ROOT / ".brapai/marketplace")
    parser.add_argument(
        "--setup-only",
        action="store_true",
        help="Build the standalone setup skill without an installed runtime",
    )
    args = parser.parse_args()
    print(prepare(args.gateway, args.output, args.setup_only))
