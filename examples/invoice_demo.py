"""Run the local invoice reconciliation demonstration."""

from brapai.cli import main as cli_main


def main() -> None:
    """Run the invoice reconciliation demo scenario."""
    raise SystemExit(cli_main(["demo", "--no-color"]))


if __name__ == "__main__":
    main()
