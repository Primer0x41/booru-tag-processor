"""CSV exporters and build pipeline orchestration."""

import asyncio
from datetime import datetime
import os
import shutil
import time

import pandas as pd

from tagproc import project_root
from tagproc.console.widgets import build_progress
from tagproc.core.ir import to_canonical_cat
from tagproc.core.merge import filter_blacklisted, merge_multi_tags, merge_tags, prune_alias_collisions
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
    if settings and settings.get("output_dir"):
        return str(settings["output_dir"])
    return str(project_root() / "output")


def write_csv(
    df: pd.DataFrame,
    filename_prefix: str,
    output_base: str | None = None,
    quiet: bool = False,
) -> str:
    """Save a tag DataFrame as a headerless CSV in output/tag_lists."""
    base = output_base or str(project_root() / "output")
    output_folder = os.path.join(base, "tag_lists")
    os.makedirs(output_folder, exist_ok=True)

    current_date = datetime.now().strftime("%Y-%m-%d")
    output_path = os.path.join(output_folder, f"{filename_prefix}_{current_date}.csv")
    df.to_csv(output_path, index=False, header=False)
    if not quiet:
        print(f"CSV file has been saved as '{output_path}'")
    return output_path


def save_krita_csv(
    df: pd.DataFrame,
    is_e621_df: bool,
    output_base: str | None = None,
    quiet: bool = False,
) -> str:
    """Save a Krita AI Diffusion compatible CSV (with header and excluded types 6/7/8)."""
    base = output_base or str(project_root() / "output")
    output_folder = os.path.join(base, "tag_lists", "krita_ai_compatible")
    os.makedirs(output_folder, exist_ok=True)

    krita_df = df[["name", "category", "post_count", "aliases"]].copy()
    krita_df.columns = ["tag", "type", "count", "aliases"]
    krita_df = krita_df[(krita_df["type"] != 6) & (krita_df["type"] != 7) & (krita_df["type"] != 8)]

    filename = "e621 NSFW.csv" if is_e621_df else "Danbooru NSFW.csv"
    output_path = os.path.join(output_folder, filename)
    krita_df.to_csv(output_path, index=False, header=True)
    if not quiet:
        print(f"Krita Compatible CSV file has been saved as '{output_path}'")
    return output_path


def run_build(settings: dict, console=None) -> dict:
    """Execute scraping, filtering, merging, optional snapshot persistence, and CSV export."""
    start = time.monotonic()
    output_base = _base_output_dir(settings)

    dbr_df, e621_df, gelbooru_df = pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    extra_dfs: dict[str, pd.DataFrame] = {}
    implications_dfs: dict[str, pd.DataFrame] = {}
    choice_site = settings["choice_site"]

    def _run_fetch(progress_ctx):
        nonlocal dbr_df, e621_df, gelbooru_df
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
                e6_task_ids[target_name] = progress_ctx.add_task(
                    f"e621 {target_name.replace('e621_', '')}", total=total or None, completed=downloaded, status=status
                )
            else:
                progress_ctx.update(e6_task_ids[target_name], total=total or None, completed=downloaded, status=status)

        cb_dbr, finish_dbr = _make_scrape_cb("Danbooru")
        cb_e6 = _on_e6 if progress_ctx is not None else None

        if "sites_list" in settings:
            selected = list(settings["sites_list"])
            source_opts = settings.get("source_options", {})

            def _site_settings(site: str) -> dict:
                merged_s = dict(settings)
                merged_s.update(source_opts.get(site, {}))
                return merged_s

            if "danbooru" in selected:
                dbr_df = danbooru_provider.fetch_tags(_site_settings("danbooru"), on_progress=cb_dbr)
                finish_dbr()
            if "e621" in selected:
                e621_df = e621_provider.fetch_tags(_site_settings("e621"), on_progress=cb_e6)
            if "gelbooru" in selected:
                cb_gb, finish_gb = _make_scrape_cb()
                gelbooru_df = get_provider("gelbooru").fetch_tags(_site_settings("gelbooru"), on_progress=cb_gb)
                finish_gb()
            extras = [s for s in selected if s not in ("danbooru", "e621", "gelbooru")]
            if extras:
                extra_cbs = {s: _make_scrape_cb() for s in extras}

                async def _fetch_sel_extra():
                    return await asyncio.gather(
                        *(asyncio.to_thread(get_provider(s).fetch_tags, _site_settings(s), extra_cbs[s][0]) for s in extras)
                    )

                results = asyncio.run(_fetch_sel_extra())
                for _, finish_fn in extra_cbs.values():
                    finish_fn()
                for site_name, site_df in zip(extras, results):
                    extra_dfs[site_name] = site_df
        elif choice_site == 1:
            dbr_df = danbooru_provider.fetch_tags(settings, on_progress=cb_dbr)
            finish_dbr()
        elif choice_site == 2:
            e621_df = e621_provider.fetch_tags(settings, on_progress=cb_e6)
        elif choice_site == 3:
            dbr_df = danbooru_provider.fetch_tags(settings, on_progress=cb_dbr)
            finish_dbr()
            e621_df = e621_provider.fetch_tags(settings, on_progress=cb_e6)
        elif choice_site == 4:
            cb_gb, finish_gb = _make_scrape_cb()
            gelbooru_df = get_provider("gelbooru").fetch_tags(settings, on_progress=cb_gb)
            finish_gb()
        elif choice_site == 5:
            extra_sites = settings.get("extra_sites", [])
            if extra_sites:
                extra_cbs = {s: _make_scrape_cb() for s in extra_sites}

                async def _fetch_all_extra():
                    return await asyncio.gather(
                        *(asyncio.to_thread(get_provider(s).fetch_tags, settings, extra_cbs[s][0]) for s in extra_sites)
                    )

                results = asyncio.run(_fetch_all_extra())
                for _, finish_fn in extra_cbs.values():
                    finish_fn()
                for site_name, site_df in zip(extra_sites, results):
                    extra_dfs[site_name] = site_df
        else:
            raise ValueError(f"Unsupported choice_site: {choice_site}")

        if settings.get("incl_implications") and (settings.get("save_snapshot") or settings.get("save_parquet")):
            if not dbr_df.empty:
                dbr_imp_settings = dict(settings)
                if "sites_list" in settings:
                    dbr_imp_settings.update(settings.get("source_options", {}).get("danbooru", {}))
                implications_dfs["danbooru"] = danbooru_provider.fetch_implications(
                    dbr_imp_settings, on_progress=cb_dbr
                )
                finish_dbr()
            if not e621_df.empty:
                e6_imp_settings = dict(settings)
                if "sites_list" in settings:
                    e6_imp_settings.update(settings.get("source_options", {}).get("e621", {}))
                implications_dfs["e621"] = e621_provider.fetch_implications(
                    e6_imp_settings, on_progress=cb_e6
                )

    if console is not None:
        with build_progress(console) as progress:
            _run_fetch(progress)
    else:
        _run_fetch(None)

    files_written: list[str] = []
    file_details: list[dict] = []
    row_counts: dict[str, int] = {}
    dataset_stats: dict[str, dict] = {}
    implication_counts: dict[str, int] = {}
    snapshot_sources: dict[str, pd.DataFrame] = {}
    snapshot_path: str | None = None
    snapshot_latest_path: str | None = None
    parquet_files: dict[str, str] = {}
    quiet = console is not None

    def _count_aliases(df: pd.DataFrame) -> int:
        if df.empty or "aliases" not in df.columns:
            return 0
        return int((df["aliases"].astype(str).str.strip() != "").sum())

    def _record_file(path: str, kind: str, rows: int | None = None) -> str:
        size_bytes = os.path.getsize(path) if os.path.exists(path) else 0
        file_details.append({"path": path, "kind": kind, "rows": rows, "size_bytes": size_bytes})
        return path

    def _process_and_save():
        nonlocal dbr_df, e621_df, gelbooru_df, snapshot_path, snapshot_latest_path, parquet_files
        excl_cats = settings.get("exclude_categories", [])

        def _process_source(name: str, raw_df: pd.DataFrame) -> pd.DataFrame:
            raw_rows = len(raw_df)
            clean_df = filter_blacklisted(raw_df)
            snapshot_sources[name] = clean_df
            export_df = _drop_categories(clean_df, name, excl_cats)
            filtered_removed = raw_rows - len(export_df)
            files_written.append(_record_file(write_csv(export_df, name, output_base=output_base, quiet=quiet), "csv", len(export_df)))
            row_counts[name] = len(export_df)
            dataset_stats[name] = {
                "raw_rows": raw_rows,
                "filtered_removed": filtered_removed,
                "final_rows": len(export_df),
                "with_aliases": _count_aliases(export_df),
                "implications": len(implications_dfs.get(name, [])),
            }
            return clean_df

        if not dbr_df.empty:
            dbr_df = _process_source("danbooru", dbr_df)

        if not e621_df.empty:
            e621_df = _process_source("e621", e621_df)

        if not gelbooru_df.empty:
            gelbooru_df = _process_source("gelbooru", gelbooru_df)

        for site_name, site_df in extra_dfs.items():
            if not site_df.empty:
                extra_dfs[site_name] = _process_source(site_name, site_df)

        merge_sources = settings.get("merge_sources")
        if merge_sources and len(merge_sources) >= 2:
            all_clean: dict[str, pd.DataFrame] = {}
            if not dbr_df.empty:
                all_clean["danbooru"] = _drop_categories(dbr_df, "danbooru", excl_cats)
            if not e621_df.empty:
                all_clean["e621"] = _drop_categories(e621_df, "e621", excl_cats)
            if not gelbooru_df.empty:
                all_clean["gelbooru"] = _drop_categories(gelbooru_df, "gelbooru", excl_cats)
            for s_name, s_df in extra_dfs.items():
                if not s_df.empty:
                    all_clean[s_name] = _drop_categories(s_df, s_name, excl_cats)
            to_merge = {s: all_clean[s] for s in merge_sources if s in all_clean}
            if len(to_merge) >= 2:
                mode_str = settings.get("merge_mode", "sum")
                merged_df = merge_multi_tags(to_merge, merge_mode=mode_str)
                prefix = "danbooru_e621_merged" if set(to_merge) == {"danbooru", "e621"} else f"{'_'.join(to_merge)}_merged"
                files_written.append(_record_file(write_csv(merged_df, prefix, output_base=output_base, quiet=quiet), "csv", len(merged_df)))
                row_counts["merged"] = len(merged_df)
                dataset_stats["merged"] = {
                    "raw_rows": len(merged_df),
                    "filtered_removed": 0,
                    "final_rows": len(merged_df),
                    "with_aliases": _count_aliases(merged_df),
                    "implications": 0,
                }
        elif not dbr_df.empty and not e621_df.empty and "sites_list" not in settings:
            dbr_for_merge = _drop_categories(dbr_df, "danbooru", excl_cats)
            e6_for_merge = _drop_categories(e621_df, "e621", excl_cats)
            merged_df = merge_tags(dbr_for_merge, e6_for_merge, settings["merged_post_count_type"])
            merged_df = prune_alias_collisions(merged_df)
            files_written.append(
                _record_file(write_csv(merged_df, "danbooru_e621_merged", output_base=output_base, quiet=quiet), "csv", len(merged_df))
            )
            row_counts["merged"] = len(merged_df)
            dataset_stats["merged"] = {
                "raw_rows": len(merged_df),
                "filtered_removed": 0,
                "final_rows": len(merged_df),
                "with_aliases": _count_aliases(merged_df),
                "implications": 0,
            }

        if settings.get("create_krita_csv") == "y":
            if not dbr_df.empty:
                dbr_krita_df = _drop_categories(dbr_df, "danbooru", excl_cats)
                dbr_krita_filtered = dbr_krita_df[~dbr_krita_df["category"].isin([6, 7, 8])]
                krita_rows = len(dbr_krita_filtered)
                files_written.append(
                    _record_file(save_krita_csv(dbr_krita_df, is_e621_df=False, output_base=output_base, quiet=quiet), "krita", krita_rows)
                )
                row_counts["krita_danbooru"] = krita_rows
                dataset_stats["krita_danbooru"] = {
                    "raw_rows": len(dbr_krita_df),
                    "filtered_removed": len(dbr_krita_df) - krita_rows,
                    "final_rows": krita_rows,
                    "with_aliases": _count_aliases(dbr_krita_filtered),
                    "implications": 0,
                }
            if not e621_df.empty:
                e6_krita_df = _drop_categories(e621_df, "e621", excl_cats)
                e6_krita_filtered = e6_krita_df[~e6_krita_df["category"].isin([6, 7, 8])]
                krita_rows = len(e6_krita_filtered)
                files_written.append(
                    _record_file(save_krita_csv(e6_krita_df, is_e621_df=True, output_base=output_base, quiet=quiet), "krita", krita_rows)
                )
                row_counts["krita_e621"] = krita_rows
                dataset_stats["krita_e621"] = {
                    "raw_rows": len(e6_krita_df),
                    "filtered_removed": len(e6_krita_df) - krita_rows,
                    "final_rows": krita_rows,
                    "with_aliases": _count_aliases(e6_krita_filtered),
                    "implications": 0,
                }

        if (settings.get("save_snapshot") or settings.get("save_parquet")) and snapshot_sources:
            date_str = datetime.now().strftime("%Y-%m-%d")
            snap_dir = os.path.join(output_base, "snapshots")
            snapshot_path = os.path.join(snap_dir, f"snapshot_{date_str}.sqlite")
            with SnapshotStore(snapshot_path) as store:
                for src_name, src_df in snapshot_sources.items():
                    store.upsert_tags(src_name, src_df, kind="build")
                for imp_src, imp_df in implications_dfs.items():
                    if imp_src in snapshot_sources:
                        implication_counts[imp_src] = (
                            store.upsert_implications(imp_src, imp_df) if not imp_df.empty else 0
                        )
                if settings.get("save_parquet"):
                    parquet_files = store.export_parquet(os.path.join(snap_dir, f"parquet_{date_str}"))
            latest_path = os.path.join(snap_dir, "snapshot_latest.sqlite")
            shutil.copy2(snapshot_path, latest_path)
            snapshot_latest_path = latest_path
            _record_file(snapshot_path, "sqlite")
            _record_file(latest_path, "sqlite")
            for pq_path in parquet_files.values():
                _record_file(pq_path, "parquet")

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
            "exclude_categories": list(excl_cats_val) if (excl_cats_val := settings.get("exclude_categories")) else [],
        },
        "files_written": files_written,
        "file_details": file_details,
        "row_counts": row_counts,
        "dataset_stats": dataset_stats,
        "implication_counts": implication_counts,
        "snapshot_path": snapshot_path,
        "snapshot_latest_path": snapshot_latest_path,
        "parquet_files": parquet_files,
        "duration_seconds": round(time.monotonic() - start, 3),
    }
