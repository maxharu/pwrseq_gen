"""Power Sequence Generator - application entry point."""

from core.applog import setup_logging
from gui import run_gui

if __name__ == "__main__":
    setup_logging()
    raise SystemExit(run_gui())
