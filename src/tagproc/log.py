"""Structured Rich logging and CI summary helpers."""

import json
import logging

from rich.console import Console
from rich.logging import RichHandler

console = Console()
err_console = Console(stderr=True)


def configure_logging(verbose: bool = False) -> None:
    """Configure Rich logging once for CLI and console runs."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=err_console, rich_tracebacks=True, show_path=False)],
        force=True,
    )


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def emit_json_summary(summary: dict) -> None:
    """Print machine-readable JSON summary to stdout."""
    print(json.dumps(summary, indent=2, default=str))
