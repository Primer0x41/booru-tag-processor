"""Interactive Rich + prompt_toolkit REPL console (`tagproc>`)."""

from dataclasses import replace
import os
from pathlib import Path
import shlex

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import NestedCompleter
from prompt_toolkit.history import FileHistory, InMemoryHistory
from rich.console import Console
from rich.table import Table
import typer

from tagproc.config import BuildConfig
from tagproc.console.widgets import (
    print_banner,
    render_build_summary,
)
from tagproc.console.wizard import run_wizard
from tagproc.exporters.csv import run_build
from tagproc.log import console as default_console


def _split_command(line: str) -> list[str]:
    """Split a REPL command line without mangling Windows backslashes."""
    parts = shlex.split(line, posix=os.name != "nt")
    if os.name == "nt":
        cleaned = []
        for tok in parts:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
                cleaned.append(tok[1:-1])
            else:
                cleaned.append(tok)
        return cleaned
    return parts


class TagProcConsole:
    """Interactive REPL shell for configuring, scraping, searching, and exporting tag lists."""

    def __init__(self, config: BuildConfig | None = None, console: Console | None = None):
        self.config = config or BuildConfig()
        self.console = console or default_console
        self._last_summary: dict | None = None

    def _build_completer(self) -> NestedCompleter:
        site_choices = {
            "danbooru": None,
            "e621": None,
            "danbooru,e621": None,
            "gelbooru": None,
            "rule34": None,
            "yandere": None,
            "konachan": None,
        }
        return NestedCompleter.from_nested_dict(
            {
                "help": None,
                "wizard": None,
                "run": {
                    "--sites": site_choices,
                    "--merged-count": {"danbooru": None, "e621": None, "sum": None},
                    "--min-posts": None,
                    "--krita": None,
                    "--no-aliases": None,
                    "--danbooru-user-id": None,
                    "--output-dir": None,
                    "--config": None,
                    "--exclude-categories": None,
                    "--snapshot": None,
                    "--no-snapshot": None,
                    "--parquet": None,
                    "--keyset": None,
                    "--implications": None,
                },
                "export": {
                    "split-csv": None,
                    "budgeted-csv": None,
                    "legacy-csv": None,
                    "wildcards": None,
                    "all": None,
                    "--top-n": None,
                    "--min-posts": None,
                    "--max-rows": None,
                    "--format": {"yaml": None, "txt": None, "both": None},
                    "--krita": None,
                },
                "search": {"--limit": None, "--file": None, "--snapshot": None, "--source": None, "--category": None},
                "clear": None,
                "exit": None,
            }
        )

    def _create_session(self) -> PromptSession:
        try:
            history_path = Path.home() / ".tagproc_history"
            history = FileHistory(str(history_path))
        except Exception:
            history = InMemoryHistory()
        return PromptSession(completer=self._build_completer(), history=history, complete_while_typing=False)

    def _cmd_help(self) -> None:
        table = Table(title="Console Commands", header_style="bold cyan")
        table.add_column("Command", style="green")
        table.add_column("Description", style="white")
        commands = [
            ("wizard", "Guided interactive setup & build"),
            ("run [flags]", "Run build (--sites, --min-posts, --krita, --no-aliases, --parquet, --keyset)"),
            ("export <target>", "Compile split-csv, budgeted-csv, legacy-csv, wildcards, or all from snapshot"),
            ("search <query> [flags]", "Search SQLite snapshot (or latest CSV fallback)"),
            ("clear / exit", "Clear screen or exit console"),
        ]
        for cmd, desc in commands:
            table.add_row(cmd, desc)
        self.console.print(table)

    def _cmd_run(self, args: list[str]) -> None:
        if "--config" in args:
            idx = args.index("--config")
            if idx + 1 >= len(args):
                raise ValueError("--config requires a file path")
            cfg = BuildConfig.from_toml(args[idx + 1])
        else:
            cfg = replace(self.config, exclude_categories=list(self.config.exclude_categories))
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--config" and i + 1 < len(args):
                i += 2
            elif tok == "--sites" and i + 1 < len(args):
                cfg.sites = args[i + 1]
                i += 2
            elif tok == "--merged-count" and i + 1 < len(args):
                cfg.merge_mode = args[i + 1]
                i += 2
            elif tok == "--min-posts" and i + 1 < len(args):
                cfg.min_posts = int(args[i + 1])
                i += 2
            elif tok == "--danbooru-user-id" and i + 1 < len(args):
                cfg.danbooru_user_id = int(args[i + 1])
                i += 2
            elif tok == "--output-dir" and i + 1 < len(args):
                cfg.output_dir = args[i + 1]
                i += 2
            elif tok == "--exclude-categories" and i + 1 < len(args):
                cfg.exclude_categories = [c.strip().lower() for c in args[i + 1].split(",") if c.strip()]
                i += 2
            elif tok == "--krita":
                cfg.krita = True
                i += 1
            elif tok == "--no-krita":
                cfg.krita = False
                i += 1
            elif tok == "--aliases":
                cfg.aliases = True
                i += 1
            elif tok == "--no-aliases":
                cfg.aliases = False
                i += 1
            elif tok == "--snapshot":
                cfg.snapshot = True
                i += 1
            elif tok == "--no-snapshot":
                cfg.snapshot = False
                i += 1
            elif tok == "--parquet":
                cfg.parquet = True
                i += 1
            elif tok == "--keyset":
                cfg.keyset = True
                i += 1
            elif tok == "--implications":
                cfg.implications = True
                i += 1
            else:
                raise ValueError(f"Unknown run option: {tok}")

        summary = run_build(cfg.to_settings(), console=self.console)
        self._last_summary = summary
        render_build_summary(self.console, summary)

    def _delegate_cli(self, cmd: str, args: list[str]) -> None:
        """Forward a command directly to the Typer CLI app to avoid duplicate flag parsers."""
        import tagproc.cli as cli_mod

        fwd = [cmd, *args]
        if (
            cmd in ("search", "export")
            and self.config.output_dir
            and "--output-dir" not in args
            and "-o" not in args
        ):
            fwd.extend(["--output-dir", str(self.config.output_dir)])

        prev_console = cli_mod.console
        cli_mod.console = self.console
        try:
            cli_mod.app(fwd, standalone_mode=False)
        except (typer.Exit, SystemExit) as exc:
            code = getattr(exc, "exit_code", getattr(exc, "code", 0))
            if code != 0:
                return
        finally:
            cli_mod.console = prev_console

    def execute_line(self, line: str) -> bool:
        """Execute a single REPL command line. Returns False to exit."""
        stripped = line.strip()
        if not stripped:
            return True

        parts = _split_command(stripped)
        cmd, args = parts[0].lower(), parts[1:]

        if cmd in ("exit", "quit", "q"):
            return False
        if cmd == "help":
            self._cmd_help()
        elif cmd == "clear":
            if self.console.is_terminal:
                os.system("cls" if os.name == "nt" else "clear")
            else:
                self.console.clear()
            print_banner(self.console)
        elif cmd == "wizard":
            settings = run_wizard(console=self.console)
            summary = run_build(settings, console=self.console)
            self._last_summary = summary
            render_build_summary(self.console, summary)
        elif cmd == "run":
            self._cmd_run(args)
        elif cmd in ("search", "export"):
            self._delegate_cli(cmd, args)
        else:
            self.console.print(f"[red]Unknown command '{cmd}'. Type 'help' for available commands.[/red]")
        return True

    def run(self) -> None:
        """Start the interactive prompt_toolkit REPL loop."""
        print_banner(self.console)
        session = self._create_session()
        while True:
            try:
                line = session.prompt("tagproc> ")
            except EOFError:
                self.console.print("\n[dim]Bye.[/dim]")
                break
            except KeyboardInterrupt:
                self.console.print()
                continue
            try:
                if not self.execute_line(line):
                    break
            except KeyboardInterrupt:
                self.console.print("\n[yellow]Cancelled.[/yellow]")
            except Exception as exc:
                self.console.print(f"[red]Error:[/red] {exc}")


def launch_console(config: BuildConfig | None = None) -> None:
    """Entry point to open the interactive REPL console."""
    TagProcConsole(config=config).run()
