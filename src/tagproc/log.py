"""Structured Rich logging and CI summary helpers."""

import json
import logging
from logging.handlers import RotatingFileHandler

from rich.console import Console
from rich.logging import RichHandler

from tagproc import project_root
from tagproc.config import default_output_dir

console = Console()
err_console = Console(stderr=True)


def configure_logging(verbose: bool = False) -> None:
    """Configure Rich logging and rotating file logs for CLI and console runs."""
    level = logging.DEBUG if verbose else logging.INFO
    rich_handler = RichHandler(console=err_console, rich_tracebacks=True, show_path=False)
    rich_handler.setFormatter(logging.Formatter("%(message)s", datefmt="[%X]"))

    handlers: list[logging.Handler] = [rich_handler]
    try:
        log_dir = default_output_dir(root=project_root()) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "tagproc.log",
            maxBytes=5_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handlers.append(file_handler)
    except OSError:
        pass

    logging.basicConfig(
        level=level,
        handlers=handlers,
        force=True,
    )


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def emit_json_summary(summary: dict) -> None:
    """Print machine-readable JSON summary to stdout."""
    print(json.dumps(summary, indent=2, default=str))
