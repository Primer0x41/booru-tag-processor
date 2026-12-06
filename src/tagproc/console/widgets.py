"""Rich UI widgets for the interactive console and CLI."""

import os

from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table


def build_progress(console: Console) -> Progress:
    """Create a Rich Progress instance for live in-place scraping and download tracking."""
    return Progress(
        SpinnerColumn(),
        TextColumn("[bold cyan]{task.description}[/bold cyan]"),
        BarColumn(bar_width=28),
        TaskProgressColumn(),
        TextColumn("[dim]{task.fields[status]}[/dim]"),
        TimeElapsedColumn(),
        console=console,
        transient=False,
    )

from tagproc.config import BuildConfig


def print_banner(console: Console) -> None:
    """Render the startup banner for the interactive console."""
    body = (
        "[bold cyan]Booru Tag Processor[/bold cyan] — Interactive Booru Tag Console\n"
        "[dim]Commands:[/dim] [green]wizard[/green], [green]run[/green], [green]export[/green], "
        "[green]search[/green], [green]help[/green], [green]exit[/green]\n"
        "[dim]Tip: Press Tab for completions or type 'wizard' for guided tag-list creation.[/dim]"
    )
    console.print(Panel.fit(body, border_style="cyan"))


def render_config_table(console: Console, cfg: BuildConfig) -> None:
    """Display active BuildConfig values in a Rich table."""
    table = Table(title="Active Build Configuration", show_header=True, header_style="bold magenta")
    table.add_column("Setting", style="cyan")
    table.add_column("Value", style="white")
    for field_name in (
        "sites",
        "merge_mode",
        "min_posts",
        "aliases",
        "dbr_deleted_aliases",
        "e6_pending_aliases",
        "e6_deleted_aliases",
        "krita",
        "danbooru_user_id",
        "output_dir",
    ):
        val = getattr(cfg, field_name)
        table.add_row(field_name, str(val if val is not None else "<default>"))
    console.print(table)


def _format_duration(seconds: float) -> str:
    if seconds >= 60:
        mins, secs = divmod(seconds, 60)
        return f"{int(mins)}m {secs:.1f}s"
    return f"{seconds:.2f}s"


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def _rel_path(path: str, base_dir: str | None) -> str:
    if not base_dir:
        return path
    try:
        rel = os.path.relpath(path, base_dir)
        return rel if not rel.startswith("..") else path
    except ValueError:
        return path


def render_build_summary(console: Console, summary: dict) -> None:
    """Render build configuration, dataset stats, and output artifacts after a build run."""
    duration = _format_duration(float(summary.get("duration_seconds", 0) or 0))
    output_dir = summary.get("output_dir")
    opts = summary.get("build_options") or {}

    header_lines = [f"[bold green]Build Complete[/bold green] in [bold yellow]{duration}[/bold yellow]"]
    if output_dir:
        header_lines.append(f"[dim]Output:[/dim] {output_dir}")
    if opts:
        excl = ", ".join(opts.get("exclude_categories") or []) or "none"
        header_lines.append(
            f"[dim]Options:[/dim] min_posts={opts.get('min_posts', 0)} | "
            f"merge={opts.get('merge_mode', 'sum')} | "
            f"aliases={'yes' if opts.get('aliases') else 'no'} | "
            f"implications={'yes' if opts.get('implications') else 'no'} | "
            f"tag_groups={'yes' if opts.get('tag_groups') else 'no'} | "
            f"excluded={excl}"
        )
    console.print(Panel.fit("\n".join(header_lines), border_style="green"))

    dataset_stats = summary.get("dataset_stats") or {}
    row_counts = summary.get("row_counts") or {}
    implication_counts = summary.get("implication_counts") or {}
    tag_group_counts = summary.get("tag_group_counts") or {}
    if dataset_stats:
        ds_table = Table(title="Dataset Summary", header_style="bold cyan")
        ds_table.add_column("Target", style="cyan")
        ds_table.add_column("Rows", justify="right", style="yellow")
        ds_table.add_column("With Aliases", justify="right", style="green")
        ds_table.add_column("Filtered", justify="right", style="dim")
        has_imps = any(s.get("implications", 0) > 0 for s in dataset_stats.values()) or bool(implication_counts)
        has_tgs = any(s.get("tag_groups", 0) > 0 for s in dataset_stats.values()) or bool(tag_group_counts)
        if has_imps:
            ds_table.add_column("Implications", justify="right", style="magenta")
        if has_tgs:
            ds_table.add_column("Tag Groups", justify="right", style="blue")
        for name, stats in dataset_stats.items():
            row = [
                name,
                f"{stats.get('final_rows', row_counts.get(name, 0)):,}",
                f"{stats.get('with_aliases', 0):,}",
                f"{stats.get('filtered_removed', 0):,}",
            ]
            if has_imps:
                imp_val = implication_counts.get(name, stats.get("implications", 0))
                row.append(f"{imp_val:,}" if imp_val else "-")
            if has_tgs:
                tg_val = tag_group_counts.get(name, stats.get("tag_groups", 0))
                row.append(f"{tg_val:,}" if tg_val else "-")
            ds_table.add_row(*row)
        console.print(ds_table)
    elif row_counts:
        table = Table(title=f"Dataset Summary ({duration})", header_style="bold cyan")
        table.add_column("Target", style="cyan")
        table.add_column("Rows", justify="right", style="yellow")
        for name, count in row_counts.items():
            table.add_row(name, f"{count:,}")
        console.print(table)

    file_details = summary.get("file_details") or []
    if file_details:
        kind_labels = {"csv": "CSV", "krita": "Krita", "sqlite": "SQLite", "parquet": "Parquet"}
        art_table = Table(title="Output Artifacts", header_style="bold green")
        art_table.add_column("Type", style="magenta")
        art_table.add_column("Rows", justify="right", style="yellow")
        art_table.add_column("Size", justify="right", style="cyan")
        art_table.add_column("Path", style="white")
        for item in file_details:
            kind = kind_labels.get(str(item.get("kind", "")), str(item.get("kind", "")).upper())
            rows_val = item.get("rows")
            rows_str = f"{rows_val:,}" if isinstance(rows_val, int) else "-"
            size_str = _format_size(int(item.get("size_bytes", 0) or 0))
            rel = _rel_path(str(item.get("path", "")), output_dir)
            art_table.add_row(kind, rows_str, size_str, rel)
        console.print(art_table)
    else:
        for path in summary.get("files_written", []):
            console.print(f"  [green]•[/green] {_rel_path(str(path), output_dir)}")


def render_search_results(console: Console, rows: list[dict], query: str, source_file: str) -> None:
    """Display matching tags from SQLite FTS5 snapshot or local CSV search."""
    table = Table(title=f"Search '{query}' in {source_file}", header_style="bold cyan")
    has_source = any("source" in row for row in rows)
    if has_source:
        table.add_column("Source", style="cyan")
    table.add_column("Tag", style="bold white")
    table.add_column("Category", justify="right", style="magenta")
    table.add_column("Posts", justify="right", style="yellow")
    table.add_column("Aliases", style="dim")
    for row in rows:
        cat = row.get("canonical_category", row.get("category", ""))
        aliases = str(row.get("aliases") or "").strip() or "(none)"
        vals = [str(row["name"]), str(cat), f"{int(row['post_count']):,}", aliases]
        if has_source:
            vals.insert(0, str(row.get("source", "")))
        table.add_row(*vals)
    console.print(table)
