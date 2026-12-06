"""Typer CLI entrypoint (`tagproc`) with interactive console fallback."""

import contextlib
import logging
from pathlib import Path
import sys
from typing import Optional

import pandas as pd
import typer

from tagproc.config import BuildConfig, default_output_dir
from tagproc.console.widgets import (
    render_build_summary,
    render_config_table,
    render_search_results,
)
from tagproc.console.wizard import run_wizard
from tagproc.core.store import SnapshotStore
from tagproc.exporters.compilers import export_budgeted_csv, export_legacy_csv, export_split_csv
from tagproc.exporters.csv import run_build
from tagproc.exporters.wildcards import export_wildcards
from tagproc.log import configure_logging, console, emit_json_summary

app = typer.Typer(
    name="tagproc",
    help="Multi-source booru tag list processor, compiler, and interactive console.",
    no_args_is_help=False,
)


def resolve_snapshot(snapshot_db: Path | None, output_dir: Path | None = None) -> Path | None:
    """Resolve explicit snapshot path, snapshot_latest.sqlite, or newest .sqlite in output/snapshots/."""
    if snapshot_db is not None:
        return snapshot_db
    snap_dir = default_output_dir(output_dir) / "snapshots"
    latest = snap_dir / "snapshot_latest.sqlite"
    if latest.exists():
        return latest
    if snap_dir.exists():
        dbs = sorted(
            (p for p in snap_dir.glob("*.sqlite") if not p.name.startswith("staging_")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if dbs:
            return dbs[0]
    return latest


def _find_latest_csv(output_dir: Path | None = None) -> Path | None:
    base = default_output_dir(output_dir) / "tag_lists"
    if not base.exists():
        return None
    csvs = sorted(base.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    return csvs[0] if csvs else None


@app.callback(invoke_without_command=True)
def default_entry(
    ctx: typer.Context,
    wizard: bool = typer.Option(False, "--wizard", help="Launch the guided setup wizard directly."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
) -> None:
    """Launch the interactive console when no subcommand is given."""
    if verbose or ctx.invoked_subcommand is None or not logging.getLogger().handlers:
        configure_logging(verbose=verbose)
    if ctx.invoked_subcommand is not None:
        return
    if wizard:
        run_wizard_command()
        return
    from tagproc.console.repl import launch_console

    launch_console()


@app.command("wizard")
def run_wizard_command() -> None:
    """Run the guided interactive wizard and execute the selected job."""
    settings = run_wizard(console=console)
    summary = run_build(settings, console=console)
    render_build_summary(console, summary)


@app.command("run")
def run_command(
    sites: Optional[str] = typer.Option(None, "--sites", "-s", help="Comma-separated sites: danbooru, e621, gelbooru, rule34, yandere, konachan."),
    merged_count: Optional[str] = typer.Option(None, "--merged-count", help="danbooru, e621, sum, first, or max."),
    min_posts: Optional[int] = typer.Option(None, "--min-posts", "-m", help="Minimum post count threshold."),
    aliases: Optional[bool] = typer.Option(None, "--aliases/--no-aliases", help="Include tag aliases."),
    dbr_deleted_aliases: Optional[bool] = typer.Option(
        None, "--dbr-deleted-aliases/--no-dbr-deleted-aliases", help="Include Danbooru deleted aliases."
    ),
    e6_pending_aliases: Optional[bool] = typer.Option(
        None, "--e6-pending-aliases/--no-e6-pending-aliases", help="Include e621 pending aliases."
    ),
    e6_deleted_aliases: Optional[bool] = typer.Option(
        None, "--e6-deleted-aliases/--no-e6-deleted-aliases", help="Include e621 deleted aliases."
    ),
    krita: Optional[bool] = typer.Option(None, "--krita/--no-krita", help="Export Krita AI Diffusion CSVs."),
    danbooru_user_id: Optional[int] = typer.Option(None, "--danbooru-user-id", help="Danbooru user ID for User-Agent."),
    keyset: Optional[bool] = typer.Option(None, "--keyset/--no-keyset", help="Use Danbooru keyset (b{id}) pagination."),
    snapshot: Optional[bool] = typer.Option(None, "--snapshot/--no-snapshot", help="Persist SQLite FTS5 snapshot."),
    parquet: Optional[bool] = typer.Option(None, "--parquet/--no-parquet", help="Export Parquet snapshot files."),
    implications: Optional[bool] = typer.Option(None, "--implications/--no-implications", help="Also fetch tag_implications when saving snapshots."),
    tag_groups: Optional[bool] = typer.Option(None, "--tag-groups/--no-tag-groups", help="Fetch curated wiki tag_groups for Danbooru/e621 when saving snapshots."),
    exclude_categories: Optional[str] = typer.Option(
        None, "--exclude-categories", help="Comma-separated canonical categories to exclude from CSV exports."
    ),
    output_dir: Optional[Path] = typer.Option(None, "--output-dir", "-o", help="Base output directory."),
    config_file: Optional[Path] = typer.Option(None, "--config", "-c", help="Load base settings from a TOML file."),
    json_summary: bool = typer.Option(False, "--json-summary", help="Print machine-readable JSON summary."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate config and print resolved settings without scraping."),
) -> None:
    """Run the tag-list build pipeline non-interactively."""
    try:
        cfg = BuildConfig.from_toml(config_file) if config_file else BuildConfig()
        if sites is not None:
            cfg.sites = sites
        if merged_count is not None:
            cfg.merge_mode = merged_count
        if min_posts is not None:
            cfg.min_posts = min_posts
        if aliases is not None:
            cfg.aliases = aliases
        if dbr_deleted_aliases is not None:
            cfg.dbr_deleted_aliases = dbr_deleted_aliases
        if e6_pending_aliases is not None:
            cfg.e6_pending_aliases = e6_pending_aliases
        if e6_deleted_aliases is not None:
            cfg.e6_deleted_aliases = e6_deleted_aliases
        if krita is not None:
            cfg.krita = krita
        if danbooru_user_id is not None:
            cfg.danbooru_user_id = danbooru_user_id
        if keyset is not None:
            cfg.keyset = keyset
        if snapshot is not None:
            cfg.snapshot = snapshot
        if parquet is not None:
            cfg.parquet = parquet
        if implications is not None:
            cfg.implications = implications
        if tag_groups is not None:
            cfg.tag_groups = tag_groups
        if exclude_categories is not None:
            cfg.exclude_categories = [c.strip().lower() for c in exclude_categories.split(",") if c.strip()]
        if output_dir is not None:
            cfg.output_dir = str(output_dir)

        settings = cfg.to_settings()
    except ValueError as exc:
        console.print(f"[red]Configuration error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    if dry_run:
        if json_summary:
            emit_json_summary({"dry_run": True, "settings": settings})
        else:
            render_config_table(console, cfg)
        return

    if json_summary:
        with contextlib.redirect_stdout(sys.stderr):
            summary = run_build(settings, console=None)
        emit_json_summary(summary)
    else:
        summary = run_build(settings, console=console)
        render_build_summary(console, summary)


@app.command("search")
def search_command(
    query: str = typer.Argument(..., help="Tag or alias search query."),
    snapshot_db: Optional[Path] = typer.Option(None, "--snapshot", "-d", help="SQLite snapshot path."),
    csv_file: Optional[Path] = typer.Option(None, "--file", "-f", help="Fallback CSV file to search."),
    output_dir: Optional[Path] = typer.Option(None, "--output-dir", "-o", help="Base output directory."),
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Filter by source."),
    category: Optional[str] = typer.Option(None, "--category", "-c", help="Filter by canonical category."),
    limit: int = typer.Option(20, "--limit", "-n", help="Max results."),
    json_summary: bool = typer.Option(False, "--json-summary", help="Print JSON results."),
) -> None:
    """Search tags and aliases in a SQLite snapshot or generated CSV."""
    if csv_file is None:
        if snapshot_db is not None and not snapshot_db.exists():
            console.print(f"[red]Snapshot not found:[/red] {snapshot_db}")
            raise typer.Exit(code=1)
        db_path = resolve_snapshot(snapshot_db, output_dir=output_dir)
        if db_path and db_path.exists():
            with SnapshotStore(db_path) as store:
                rows = store.search_tags(query, source=source, category=category, limit=limit)
            if json_summary:
                emit_json_summary({"query": query, "results": rows})
            elif not rows:
                console.print(f"[yellow]No tags matching '{query}' in {db_path.name}.[/yellow]")
            else:
                render_search_results(console, rows, query, db_path.name)
            return

    if source is not None or category is not None:
        console.print("[red]--source and --category require a SQLite snapshot (not supported for CSV search).[/red]")
        raise typer.Exit(code=2)

    target = csv_file or _find_latest_csv(output_dir=output_dir)
    if not target or not target.exists():
        console.print("[red]No snapshot or CSV found. Run a build first.[/red]")
        raise typer.Exit(code=1)

    df = pd.read_csv(target, header=None, keep_default_na=False, names=["name", "category", "post_count", "aliases"])
    numeric_posts = pd.to_numeric(df["post_count"], errors="coerce")
    if not df.empty and pd.isna(numeric_posts.iloc[0]):
        df = df.iloc[1:].copy()
        numeric_posts = numeric_posts.iloc[1:]
    df["post_count"] = numeric_posts.fillna(0).astype(int)
    q_low = query.lower()
    mask = df["name"].astype(str).str.lower().str.contains(q_low, regex=False) | df["aliases"].astype(str).str.lower().str.contains(q_low, regex=False)
    rows = df[mask].head(limit).to_dict("records")
    if json_summary:
        emit_json_summary({"query": query, "results": rows})
    elif not rows:
        console.print(f"[yellow]No tags matching '{query}' in {target.name}.[/yellow]")
    else:
        render_search_results(console, rows, query, target.name)


@app.command("export")
def export_command(
    target: str = typer.Argument("all", help="split-csv, budgeted-csv, legacy-csv, wildcards, or all."),
    snapshot_db: Optional[Path] = typer.Option(None, "--snapshot", "-d", help="SQLite snapshot path."),
    output_dir: Optional[Path] = typer.Option(None, "--output-dir", "-o", help="Base output directory."),
    out: Optional[Path] = typer.Option(None, "--out", help="Explicit output file or directory."),
    min_posts: int = typer.Option(25, "--min-posts", "-m", help="Minimum post count threshold."),
    max_rows: int = typer.Option(50000, "--max-rows", help="Row budget for budgeted-csv."),
    fmt: str = typer.Option("both", "--format", help="Wildcard output format: yaml, txt, or both."),
    top_n: Optional[int] = typer.Option(None, "--top-n", help="Optional per-category cap for wildcards."),
    filters: Optional[list[str]] = typer.Option(
        None, "--filter", "-F", help="Repeatable filter: series:<name>, species:<clade>, group:<name>, root:<tag>, pattern:<glob>, category:<cat>."
    ),
    spec: Optional[Path] = typer.Option(None, "--spec", help="Path to a YAML wildcard spec file."),
    only: Optional[str] = typer.Option(None, "--only", help="Comma-separated spec rule names to export."),
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Restrict wildcard export to a single snapshot source."),
    krita: bool = typer.Option(False, "--krita", help="Include Krita CSVs when exporting legacy-csv/all."),
    json_summary: bool = typer.Option(False, "--json-summary", help="Print JSON summary."),
) -> None:
    """Compile tag lists or wildcard packs from a SQLite snapshot."""
    base_out = default_output_dir(output_dir)
    db_path = resolve_snapshot(snapshot_db, output_dir=base_out)
    if not db_path or not db_path.exists():
        console.print(f"[red]Snapshot not found:[/red] {db_path}")
        raise typer.Exit(code=1)

    only_list = [o.strip() for o in only.split(",") if o.strip()] if only else None
    kind = target.strip().lower()

    def _run_export() -> dict:
        with SnapshotStore(db_path) as store:
            if kind == "split-csv":
                return export_split_csv(store, out or (base_out / "compiled" / "split"), min_post_thresh=min_posts)
            if kind == "budgeted-csv":
                return export_budgeted_csv(
                    store,
                    out or (base_out / "compiled" / f"budgeted_top{max_rows}.csv"),
                    max_rows=max_rows,
                    min_post_thresh=min_posts,
                )
            if kind == "legacy-csv":
                return export_legacy_csv(
                    store, out or base_out, min_post_thresh=min_posts, include_krita=krita, quiet=json_summary
                )
            if kind == "wildcards":
                return export_wildcards(
                    store,
                    out or (base_out / "wildcards"),
                    min_post_thresh=min_posts,
                    top_n=top_n,
                    fmt=fmt,
                    filters=filters,
                    spec_path=spec,
                    only=only_list,
                    source=source,
                )
            if kind == "all":
                root = out or (base_out / "compiled")
                return {
                    "split": export_split_csv(store, root / "split", min_post_thresh=min_posts),
                    "budgeted": export_budgeted_csv(
                        store, root / f"budgeted_top{max_rows}.csv", max_rows=max_rows, min_post_thresh=min_posts
                    ),
                    "legacy": export_legacy_csv(
                        store, root / "legacy", min_post_thresh=min_posts, include_krita=krita, quiet=json_summary
                    ),
                    "wildcards": export_wildcards(
                        store,
                        root / "wildcards",
                        min_post_thresh=min_posts,
                        top_n=top_n,
                        fmt=fmt,
                        filters=filters,
                        spec_path=spec,
                        only=only_list,
                        source=source,
                    ),
                }
            console.print(f"[red]Unknown export target '{target}'.[/red]")
            raise typer.Exit(code=2)

    if json_summary:
        with contextlib.redirect_stdout(sys.stderr):
            result = _run_export()
        emit_json_summary(result)
    else:
        _run_export()
        console.print(f"[green]Export '{kind}' complete.[/green]")
