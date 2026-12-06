"""Multi-target compilers (split canonical CSV + manifest, budgeted CSV, legacy/Krita from snapshot)."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

from tagproc.config import MERGE_ID_TO_NAME
from tagproc.core.graph import TagGraph
from tagproc.core.ir import CANONICAL_CATEGORIES
from tagproc.core.merge import filter_blacklisted, merge_multi_tags, prune_alias_collisions
from tagproc.core.store import SnapshotStore
from tagproc.exporters.csv import save_krita_csv, write_csv


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _apply_graph_aliases(df: pd.DataFrame, graph: TagGraph, preserve_existing: bool = False) -> pd.DataFrame:
    """Attach transitively resolved, collision-free aliases from TagGraph."""
    if df.empty or not graph.alias_edges:
        return df
    out = df.copy()
    resolved = graph.aliases_by_tag()
    if not preserve_existing or "aliases" not in out.columns:
        out["aliases"] = out["name"].map(lambda n: ",".join(resolved.get(str(n), [])))
        return out

    merged_col: list[str] = []
    for raw_name, existing in zip(out["name"], out["aliases"]):
        name_str = str(raw_name)
        combined = set(resolved.get(name_str, ()))
        for raw_a in str(existing or "").split(","):
            a = raw_a.strip()
            if a and a != name_str and a not in graph.canonical_tags:
                combined.add(a)
        merged_col.append(",".join(sorted(combined)))
    out["aliases"] = merged_col
    return out


def export_split_csv(
    store: SnapshotStore,
    output_dir: str | Path,
    min_post_thresh: int = 0,
) -> dict:
    """Export per-source canonical CSVs (with header) and a SHA-256 manifest.json."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    all_df = store.load_tags_df(min_post_thresh=min_post_thresh)
    manifest_files: list[dict] = []
    cycles_broken = 0

    for source, group in all_df.groupby("source", sort=True):
        source_graph = TagGraph.from_store(store, source=str(source))
        cycles_broken += len(source_graph.alias_cycles)
        cleaned = filter_blacklisted(group.copy())
        cleaned = _apply_graph_aliases(cleaned, source_graph)
        cleaned = cleaned[["name", "canonical_category", "post_count", "aliases"]].sort_values(
            by="post_count", ascending=False
        )
        target = out_dir / f"{source}_canonical.csv"
        cleaned.to_csv(target, index=False, header=True)
        manifest_files.append(
            {
                "source": str(source),
                "filename": target.name,
                "path": str(target),
                "rows": len(cleaned),
                "sha256": _sha256(target),
            }
        )

    manifest = {
        "schema_version": "1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "min_post_thresh": int(min_post_thresh),
        "canonical_categories": list(CANONICAL_CATEGORIES),
        "alias_cycles_broken": cycles_broken,
        "files": manifest_files,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"manifest_path": str(manifest_path), "files": manifest_files}


def export_budgeted_csv(
    store: SnapshotStore,
    output_path: str | Path,
    max_rows: int = 50000,
    min_post_thresh: int = 0,
    category_thresholds: dict[str, int] | None = None,
    merged_post_count_type: int = 3,
) -> dict:
    """Compile a size-budgeted headerless CSV using per-category thresholds and a top-N row cap."""
    graph = TagGraph.from_store(store)
    all_df = store.load_tags_df(min_post_thresh=min_post_thresh)
    if all_df.empty:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text("", encoding="utf-8")
        return {"path": str(out_p), "rows": 0}

    all_df = filter_blacklisted(all_df)
    if category_thresholds:
        thresholds = all_df["canonical_category"].map(category_thresholds).fillna(min_post_thresh).astype(int)
        all_df = all_df[all_df["post_count"].astype(int) >= thresholds]

    source_dfs = {
        str(src): grp[["name", "category", "post_count", "aliases"]]
        for src, grp in all_df.groupby("source", sort=True)
    }
    if not source_dfs:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text("", encoding="utf-8")
        return {"path": str(out_p), "rows": 0, "max_rows": int(max_rows)}

    mode_str = MERGE_ID_TO_NAME.get(merged_post_count_type, "sum")
    if len(source_dfs) >= 2:
        compiled = merge_multi_tags(source_dfs, merge_mode=mode_str)
    else:
        compiled = next(iter(source_dfs.values())).drop_duplicates(subset=["name"], keep="first")

    compiled = _apply_graph_aliases(compiled, graph, preserve_existing=True)
    compiled = prune_alias_collisions(compiled)
    compiled = compiled.sort_values(by="post_count", ascending=False).head(int(max_rows))

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    compiled.to_csv(out_p, index=False, header=False)
    return {"path": str(out_p), "rows": len(compiled), "max_rows": int(max_rows)}


def export_legacy_csv(
    store: SnapshotStore,
    output_base: str | Path,
    min_post_thresh: int = 25,
    merged_post_count_type: int = 3,
    include_krita: bool = False,
    quiet: bool = False,
) -> dict:
    """Compile legacy +7 CSVs (and optional Krita CSVs) directly from a cached SQLite snapshot."""
    all_df = store.load_tags_df(min_post_thresh=min_post_thresh)
    files_written: list[str] = []
    row_counts: dict[str, int] = {}
    cleaned_by_source: dict[str, pd.DataFrame] = {}

    base_str = str(output_base)
    for src_raw, group in all_df.groupby("source", sort=True):
        src = str(src_raw)
        src_df = group[["name", "category", "post_count", "aliases"]]
        src_graph = TagGraph.from_store(store, source=src)
        src_df = _apply_graph_aliases(filter_blacklisted(src_df), src_graph)
        cleaned_by_source[src] = src_df
        files_written.append(write_csv(src_df, src, output_base=base_str, quiet=quiet))
        row_counts[src] = len(src_df)

    if len(cleaned_by_source) >= 2:
        mode_str = MERGE_ID_TO_NAME.get(merged_post_count_type, "sum")
        merged_df = merge_multi_tags(cleaned_by_source, merge_mode=mode_str)
        prefix = (
            "danbooru_e621_merged"
            if set(cleaned_by_source) == {"danbooru", "e621"}
            else f"{'_'.join(cleaned_by_source)}_merged"
        )
        files_written.append(write_csv(merged_df, prefix, output_base=base_str, quiet=quiet))
        row_counts["merged"] = len(merged_df)

    if include_krita:
        if "danbooru" in cleaned_by_source:
            files_written.append(
                save_krita_csv(cleaned_by_source["danbooru"], is_e621_df=False, output_base=base_str, quiet=quiet)
            )
        if "e621" in cleaned_by_source:
            files_written.append(
                save_krita_csv(cleaned_by_source["e621"], is_e621_df=True, output_base=base_str, quiet=quiet)
            )

    return {"files_written": files_written, "row_counts": row_counts}
