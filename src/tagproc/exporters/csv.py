"""CSV exporters and build pipeline orchestration."""

import asyncio
from datetime import datetime
import os
import shutil
import time

import pandas as pd

from tagproc import project_root
from tagproc.config import MERGE_ID_TO_NAME, default_output_dir
from tagproc.console.widgets import build_progress
from tagproc.core.ir import to_canonical_cat
from tagproc.core.merge import filter_blacklisted, merge_multi_tags
from tagproc.core.store import SnapshotStore
from tagproc.providers import get_provider
from tagproc.providers import danbooru as danbooru_provider
from tagproc.providers import e621 as e621_provider


def _drop_categories(df: pd.DataFrame, source: str, exclude_categories: list[str]) -> pd.DataFrame:
    """Filter out rows whose canonical category is in exclude_categories."""
    if df.empty or not exclude_categories:
        return df
    excluded = {c.strip().lower() for c in exclude_categories if c.strip()}
    if not excluded:
        return df
    keep_mask = ~df["category"].map(lambda c: to_canonical_cat(source, c) in excluded)
    return df[keep_mask]


def _base_output_dir(settings: dict | None = None) -> str:
    return str(default_output_dir(settings.get("output_dir") if settings else None))


def write_csv(
    df: pd.DataFrame,
    filename_prefix: str,
    output_base: str | None = None,
    quiet: bool = False,
) -> str:
    """Save a tag DataFrame as a headerless CSV in output/tag_lists."""
    base = str(default_output_dir(output_base))
    output_folder = os.path.join(base, "tag_lists")
    os.makedirs(output_folder, exist_ok=True)

    current_date = datetime.now().strftime("%Y-%m-%d")
    output_path = os.path.join(output_folder, f"{filename_prefix}_{current_date}.csv")
    df.to_csv(output_path, index=False, header=False)
    if not quiet:
        print(f"CSV file has been saved as '{output_path}'")
    return output_path


def _site_settings(settings: dict, site: str) -> dict:
    """Merge top-level settings with any per-source overrides."""
    merged = dict(settings)
    merged.update(settings.get("source_options", {}).get(site, {}))
    return merged


def _filter_krita_df(df: pd.DataFrame) -> pd.DataFrame:
    """Project columns for Krita AI Diffusion and drop excluded category IDs 6/7/8."""
    krita_df = df[["name", "category", "post_count", "aliases"]].copy()
    krita_df.columns = ["tag", "type", "count", "aliases"]
    return krita_df[~krita_df["type"].isin([6, 7, 8])]


def save_krita_csv(
    df: pd.DataFrame,
    is_e621_df: bool,
    output_base: str | None = None,
    quiet: bool = False,
    prefiltered: bool = False,
) -> str:
    """Save a Krita AI Diffusion compatible CSV (with header and excluded types 6/7/8)."""
    base = str(default_output_dir(output_base))
    output_folder = os.path.join(base, "tag_lists", "krita_ai_compatible")
    os.makedirs(output_folder, exist_ok=True)

    krita_df = df if prefiltered else _filter_krita_df(df)
    filename = "e621 NSFW.csv" if is_e621_df else "Danbooru NSFW.csv"
    output_path = os.path.join(output_folder, filename)
    krita_df.to_csv(output_path, index=False, header=True)
    if not quiet:
        print(f"Krita Compatible CSV file has been saved as '{output_path}'")
    return output_path


def _resolve_selected_sites(settings: dict) -> list[str]:
    if "sites_list" in settings:
        return list(settings["sites_list"])
    choice = settings["choice_site"]
    if choice == 1:
        return ["danbooru"]
    if choice == 2:
        return ["e621"]
    if choice == 3:
        return ["danbooru", "e621"]
    if choice == 4:
        return ["gelbooru"]
    if choice == 5:
        return list(settings.get("extra_sites", []))
    raise ValueError(f"Unsupported choice_site: {choice}")


def _fetch_all_sources(
    settings: dict,
    progress_ctx,
) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """Fetch tags (plus optional implications/tag_groups) for all selected providers."""
    selected = _resolve_selected_sites(settings)
    raw_dfs: dict[str, pd.DataFrame] = {}
    implications_dfs: dict[str, pd.DataFrame] = {}
    tag_groups_dfs: dict[str, pd.DataFrame] = {}
    e6_task_ids: dict[str, int] = {}

    def _make_scrape_cb(prefix: str | None = None):
        task_ids: dict[str, int] = {}

        def _cb(target_name: str, pages_done: int, items: int) -> None:
            if progress_ctx is None:
                return
            label = f"{prefix} {target_name}" if prefix else target_name.replace("_", " ").title()
            if target_name not in task_ids:
                for prev_tid in task_ids.values():
                    progress_ctx.update(prev_tid, total=1, completed=1)
                task_ids[target_name] = progress_ctx.add_task(
                    label, total=None, status=f"page {pages_done} ({items:,} items)"
                )
            else:
                progress_ctx.update(task_ids[target_name], status=f"page {pages_done} ({items:,} items)")

        def _finish() -> None:
            if progress_ctx is None:
                return
            for tid in task_ids.values():
                progress_ctx.update(tid, total=1, completed=1)

        return (_cb if progress_ctx is not None else None), _finish

    def _on_e6(target_name: str, downloaded: int, total: int) -> None:
        if progress_ctx is None:
            return
        mb_done = downloaded / (1024 * 1024)
        mb_total = total / (1024 * 1024) if total > 0 else 0
        status = f"{mb_done:.1f}/{mb_total:.1f} MB" if total > 0 else f"{mb_done:.1f} MB"
        if target_name not in e6_task_ids:
            label = "e621 Tag Groups" if target_name == "e621_wiki_pages" else f"e621 {target_name.replace('e621_', '')}"
            e6_task_ids[target_name] = progress_ctx.add_task(
                label, total=total or None, completed=downloaded, status=status
            )
        else:
            progress_ctx.update(e6_task_ids[target_name], total=total or None, completed=downloaded, status=status)

    cb_dbr, finish_dbr = _make_scrape_cb("Danbooru")
    cb_e6 = _on_e6 if progress_ctx is not None else None

    async def _fetch_extras(sites: list[str]) -> list[pd.DataFrame]:
        extra_cbs = {s: _make_scrape_cb() for s in sites}

        def _run_one(site: str) -> pd.DataFrame:
            cb, finish_fn = extra_cbs[site]
            df = get_provider(site).fetch_tags(_site_settings(settings, site), on_progress=cb)
            finish_fn()
            return df

        return await asyncio.gather(*(asyncio.to_thread(_run_one, s) for s in sites))

    if "danbooru" in selected:
        raw_dfs["danbooru"] = danbooru_provider.fetch_tags(_site_settings(settings, "danbooru"), on_progress=cb_dbr)
        finish_dbr()
    if "e621" in selected:
        raw_dfs["e621"] = e621_provider.fetch_tags(_site_settings(settings, "e621"), on_progress=cb_e6)
    if "gelbooru" in selected:
        cb_gb, finish_gb = _make_scrape_cb()
        raw_dfs["gelbooru"] = get_provider("gelbooru").fetch_tags(_site_settings(settings, "gelbooru"), on_progress=cb_gb)
        finish_gb()
    extras = [s for s in selected if s not in ("danbooru", "e621", "gelbooru")]
    if extras:
        for site_name, site_df in zip(extras, asyncio.run(_fetch_extras(extras))):
            raw_dfs[site_name] = site_df

    wants_relations = settings.get("save_snapshot") or settings.get("save_parquet")
    if wants_relations and settings.get("incl_implications"):
        if not raw_dfs.get("danbooru", pd.DataFrame()).empty:
            implications_dfs["danbooru"] = danbooru_provider.fetch_implications(
                _site_settings(settings, "danbooru"), on_progress=cb_dbr
            )
            finish_dbr()
        if not raw_dfs.get("e621", pd.DataFrame()).empty:
            implications_dfs["e621"] = e621_provider.fetch_implications(
                _site_settings(settings, "e621"), on_progress=cb_e6
            )

    if wants_relations and settings.get("incl_tag_groups"):
        if not raw_dfs.get("danbooru", pd.DataFrame()).empty:
            tag_groups_dfs["danbooru"] = danbooru_provider.fetch_tag_groups(
                _site_settings(settings, "danbooru"), on_progress=cb_dbr
            )
            finish_dbr()
        if not raw_dfs.get("e621", pd.DataFrame()).empty:
            tag_groups_dfs["e621"] = e621_provider.fetch_tag_groups(
                _site_settings(settings, "e621"), on_progress=cb_e6
            )

    return raw_dfs, implications_dfs, tag_groups_dfs


def _count_aliases(df: pd.DataFrame) -> int:
    if df.empty or "aliases" not in df.columns:
        return 0
    return int((df["aliases"].astype(str).str.strip() != "").sum())


def _save_snapshots(
    output_base: str,
    settings: dict,
    snapshot_sources: dict[str, pd.DataFrame],
    implications_dfs: dict[str, pd.DataFrame],
    tag_groups_dfs: dict[str, pd.DataFrame],
    record_file,
) -> tuple[str | None, str | None, dict[str, str], dict[str, int], dict[str, int]]:
    """Persist SQLite snapshot, snapshot_latest.sqlite copy, and optional Parquet files."""
    if not ((settings.get("save_snapshot") or settings.get("save_parquet")) and snapshot_sources):
        return None, None, {}, {}, {}

    date_str = datetime.now().strftime("%Y-%m-%d")
    snap_dir = os.path.join(output_base, "snapshots")
    snapshot_path = os.path.join(snap_dir, f"snapshot_{date_str}.sqlite")
    implication_counts: dict[str, int] = {}
    tag_group_counts: dict[str, int] = {}
    parquet_files: dict[str, str] = {}

    with SnapshotStore(snapshot_path) as store:
        for src_name, src_df in snapshot_sources.items():
            store.upsert_tags(src_name, src_df, kind="build", rebuild_fts=False, replace_source=True)
        store.rebuild_fts()
        if settings.get("incl_implications"):
            for imp_src, imp_df in implications_dfs.items():
                if imp_src in snapshot_sources:
                    implication_counts[imp_src] = store.upsert_implications(imp_src, imp_df, replace_source=True)
        if settings.get("incl_tag_groups"):
            for tg_src, tg_df in tag_groups_dfs.items():
                if tg_src in snapshot_sources:
                    tag_group_counts[tg_src] = store.upsert_tag_groups(tg_src, tg_df, replace_source=True)
        if settings.get("save_parquet"):
            parquet_files = store.export_parquet(os.path.join(snap_dir, f"parquet_{date_str}"))

    latest_path = os.path.join(snap_dir, "snapshot_latest.sqlite")
    shutil.copy2(snapshot_path, latest_path)
    record_file(snapshot_path, "sqlite")
    record_file(latest_path, "sqlite")
    for pq_path in parquet_files.values():
        record_file(pq_path, "parquet")

    return snapshot_path, latest_path, parquet_files, implication_counts, tag_group_counts


def _export_single_sources(
    raw_dfs: dict[str, pd.DataFrame],
    implications_dfs: dict[str, pd.DataFrame],
    tag_groups_dfs: dict[str, pd.DataFrame],
    excl_cats: list[str],
    output_base: str,
    quiet: bool,
    record_file,
    row_counts: dict[str, int],
    dataset_stats: dict[str, dict],
) -> tuple[dict[str, pd.DataFrame], list[str]]:
    clean_dfs: dict[str, pd.DataFrame] = {}
    written: list[str] = []
    for name, raw_df in raw_dfs.items():
        if raw_df.empty:
            continue
        clean_df = filter_blacklisted(raw_df)
        clean_dfs[name] = clean_df
        export_df = _drop_categories(clean_df, name, excl_cats)
        written.append(record_file(write_csv(export_df, name, output_base=output_base, quiet=quiet), "csv", len(export_df)))
        row_counts[name] = len(export_df)
        dataset_stats[name] = {
            "raw_rows": len(raw_df),
            "filtered_removed": len(raw_df) - len(export_df),
            "final_rows": len(export_df),
            "with_aliases": _count_aliases(export_df),
            "implications": len(implications_dfs.get(name, [])),
            "tag_groups": len(tag_groups_dfs.get(name, [])),
        }
    return clean_dfs, written


def _export_merged_source(
    clean_dfs: dict[str, pd.DataFrame],
    settings: dict,
    excl_cats: list[str],
    output_base: str,
    quiet: bool,
    record_file,
    row_counts: dict[str, int],
    dataset_stats: dict[str, dict],
) -> list[str]:
    merge_sources = settings.get("merge_sources")
    if merge_sources and len(merge_sources) >= 2:
        target_sources = [s for s in merge_sources if s in clean_dfs]
        mode_str = settings.get("merge_mode", "sum")
    elif "danbooru" in clean_dfs and "e621" in clean_dfs and "sites_list" not in settings:
        target_sources = ["danbooru", "e621"]
        legacy_mode = settings["merged_post_count_type"]
        if legacy_mode not in MERGE_ID_TO_NAME:
            raise ValueError(f"Invalid merge_mode: {legacy_mode}")
        mode_str = MERGE_ID_TO_NAME[legacy_mode]
    else:
        return []

    if len(target_sources) < 2:
        return []

    to_merge = {s: _drop_categories(clean_dfs[s], s, excl_cats) for s in target_sources}
    merged_df = merge_multi_tags(to_merge, merge_mode=mode_str)
    prefix = "danbooru_e621_merged" if set(to_merge) == {"danbooru", "e621"} else f"{'_'.join(to_merge)}_merged"
    path = record_file(write_csv(merged_df, prefix, output_base=output_base, quiet=quiet), "csv", len(merged_df))
    row_counts["merged"] = len(merged_df)
    dataset_stats["merged"] = {
        "raw_rows": len(merged_df),
        "filtered_removed": 0,
        "final_rows": len(merged_df),
        "with_aliases": _count_aliases(merged_df),
        "implications": 0,
    }
    return [path]


def _export_krita_sources(
    clean_dfs: dict[str, pd.DataFrame],
    settings: dict,
    excl_cats: list[str],
    output_base: str,
    quiet: bool,
    record_file,
    row_counts: dict[str, int],
    dataset_stats: dict[str, dict],
) -> list[str]:
    written: list[str] = []
    for site_name, is_e6, stat_key in (
        ("danbooru", False, "krita_danbooru"),
        ("e621", True, "krita_e621"),
    ):
        if site_name in clean_dfs and _site_settings(settings, site_name).get("create_krita_csv") == "y":
            krita_input = _drop_categories(clean_dfs[site_name], site_name, excl_cats)
            krita_filtered = _filter_krita_df(krita_input)
            krita_rows = len(krita_filtered)
            written.append(
                record_file(
                    save_krita_csv(
                        krita_filtered,
                        is_e621_df=is_e6,
                        output_base=output_base,
                        quiet=quiet,
                        prefiltered=True,
                    ),
                    "krita",
                    krita_rows,
                )
            )
            row_counts[stat_key] = krita_rows
            dataset_stats[stat_key] = {
                "raw_rows": len(krita_input),
                "filtered_removed": len(krita_input) - krita_rows,
                "final_rows": krita_rows,
                "with_aliases": _count_aliases(krita_filtered),
                "implications": 0,
            }
    return written


def run_build(settings: dict, console=None) -> dict:
    """Execute scraping, filtering, merging, optional snapshot persistence, and CSV export."""
    start = time.monotonic()
    output_base = _base_output_dir(settings)

    if console is not None:
        with build_progress(console) as progress:
            raw_dfs, implications_dfs, tag_groups_dfs = _fetch_all_sources(settings, progress)
    else:
        raw_dfs, implications_dfs, tag_groups_dfs = _fetch_all_sources(settings, None)

    files_written: list[str] = []
    file_details: list[dict] = []
    row_counts: dict[str, int] = {}
    dataset_stats: dict[str, dict] = {}
    implication_counts: dict[str, int] = {}
    tag_group_counts: dict[str, int] = {}
    snapshot_path: str | None = None
    snapshot_latest_path: str | None = None
    parquet_files: dict[str, str] = {}
    quiet = console is not None

    def _record_file(path: str, kind: str, rows: int | None = None) -> str:
        size_bytes = os.path.getsize(path) if os.path.exists(path) else 0
        file_details.append({"path": path, "kind": kind, "rows": rows, "size_bytes": size_bytes})
        return path

    def _process_and_save() -> None:
        nonlocal snapshot_path, snapshot_latest_path, parquet_files, implication_counts, tag_group_counts
        excl_cats = settings.get("exclude_categories", [])
        clean_dfs, single_files = _export_single_sources(
            raw_dfs, implications_dfs, tag_groups_dfs, excl_cats, output_base, quiet, _record_file, row_counts, dataset_stats
        )
        files_written.extend(single_files)
        files_written.extend(
            _export_merged_source(clean_dfs, settings, excl_cats, output_base, quiet, _record_file, row_counts, dataset_stats)
        )
        files_written.extend(
            _export_krita_sources(clean_dfs, settings, excl_cats, output_base, quiet, _record_file, row_counts, dataset_stats)
        )

        snapshot_path, snapshot_latest_path, parquet_files, implication_counts, tag_group_counts = _save_snapshots(
            output_base, settings, clean_dfs, implications_dfs, tag_groups_dfs, _record_file
        )

    if console is not None:
        with console.status("[bold cyan]Filtering, merging, and saving tag lists...[/bold cyan]"):
            _process_and_save()
    else:
        _process_and_save()

    return {
        "output_dir": output_base,
        "build_options": {
            "min_posts": settings.get("min_post_thresh", 0),
            "merge_mode": settings.get("merge_mode", "sum"),
            "aliases": settings.get("incl_aliases") == "y",
            "implications": bool(settings.get("incl_implications")),
            "tag_groups": bool(settings.get("incl_tag_groups")),
            "exclude_categories": list(excl_cats_val) if (excl_cats_val := settings.get("exclude_categories")) else [],
        },
        "files_written": files_written,
        "file_details": file_details,
        "row_counts": row_counts,
        "dataset_stats": dataset_stats,
        "implication_counts": implication_counts,
        "tag_group_counts": tag_group_counts,
        "snapshot_path": snapshot_path,
        "snapshot_latest_path": snapshot_latest_path,
        "parquet_files": parquet_files,
        "duration_seconds": round(time.monotonic() - start, 3),
    }
