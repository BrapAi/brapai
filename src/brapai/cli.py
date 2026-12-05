"""Command-line entry point for BrapAI.

TODO:
- Add CLI commands as package capabilities are implemented.
"""

import argparse

from brapai import __version__


def main() -> int:
    """Run the BrapAI command-line interface.

    TODO:
    - Add commands for implemented package functionality.
    """
    parser = argparse.ArgumentParser(prog="brapai")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("demo", help="run the demo scenario")
    arguments = parser.parse_args()
    if arguments.command == "demo":
        print("demo not implemented yet")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
