"""Demo entry point: the fictional portfolio, built on first run. See copilot.dashboard."""

from pathlib import Path

from copilot.dashboard import main

main(repo_root=Path(__file__).resolve().parents[1])
