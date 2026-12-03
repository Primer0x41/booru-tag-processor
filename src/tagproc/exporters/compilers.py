"""Multi-target compilers (split canonical CSV + manifest, budgeted CSV, legacy/Krita from snapshot)."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

from tagproc.core.graph import TagGraph
from tagproc.core.ir import CANONICAL_CATEGORIES
from tagproc.core.merge import filter_blacklisted, merge_tags, prune_alias_collisions
from tagproc.core.store import SnapshotStore
from tagproc.exporters.csv import save_krita_csv, write_csv


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _apply_graph_aliases(df: pd.DataFrame, graph: TagGraph) -> pd.DataFrame:
    """Attach transitively resolved, collision-free aliases from TagGraph."""
    if df.empty or not graph.alias_edges:
        return df
    out = df.copy()
    resolved = graph.aliases_by_tag()
    out["aliases"] = out["name"].map(lambda n: ",".join(resolved.get(str(n), [])))
    return out


def export_split_csv(
    store: SnapshotStore,
    output_dir: str | Path,
    min_post_thresh: int = 0,
) -> dict:
    """Export per-source canonical CSVs (with header) and a SHA-256 manifest.json."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    graph = TagGraph.from_store(store)

    all_df = store.load_tags_df(min_post_thresh=min_post_thresh)
    manifest_files: list[dict] = []

    for source, group in all_df.groupby("source", sort=True):
        cleaned = filter_blacklisted(group.copy())
        cleaned = _apply_graph_aliases(cleaned, graph)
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
        "alias_cycles_broken": len(graph.alias_cycles),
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
        keep_mask = all_df.apply(
            lambda row: int(row["post_count"]) >= int(category_thresholds.get(row["canonical_category"], min_post_thresh)),
            axis=1,
        )
        all_df = all_df[keep_mask]

    dbr_df = all_df[all_df["source"] == "danbooru"][["name", "category", "post_count", "aliases"]]
    e6_df = all_df[all_df["source"] == "e621"][["name", "category", "post_count", "aliases"]]

    if not dbr_df.empty and not e6_df.empty:
        compiled = merge_tags(dbr_df, e6_df, merged_post_count_type)
    else:
        compiled = all_df[["name", "category", "post_count", "aliases"]].drop_duplicates(subset=["name"], keep="first")

    compiled = _apply_graph_aliases(compiled, graph)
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
) -> dict:
    """Compile legacy +7 CSVs (and optional Krita CSVs) directly from a cached SQLite snapshot."""
    graph = TagGraph.from_store(store)
    all_df = store.load_tags_df(min_post_thresh=min_post_thresh)
    files_written: list[str] = []
    row_counts: dict[str, int] = {}

    dbr_df = all_df[all_df["source"] == "danbooru"][["name", "category", "post_count", "aliases"]]
    e6_df = all_df[all_df["source"] == "e621"][["name", "category", "post_count", "aliases"]]

    base_str = str(output_base)
    if not dbr_df.empty:
        dbr_df = _apply_graph_aliases(filter_blacklisted(dbr_df), graph)
        files_written.append(write_csv(dbr_df, "danbooru", output_base=base_str))
        row_counts["danbooru"] = len(dbr_df)

    if not e6_df.empty:
        e6_df = _apply_graph_aliases(filter_blacklisted(e6_df), graph)
        files_written.append(write_csv(e6_df, "e621", output_base=base_str))
        row_counts["e621"] = len(e6_df)

    if not dbr_df.empty and not e6_df.empty:
        merged_df = merge_tags(dbr_df, e6_df, merged_post_count_type)
        merged_df = prune_alias_collisions(merged_df)
        files_written.append(
            write_csv(merged_df, "danbooru_e621_merged", output_base=base_str)
        )
        row_counts["merged"] = len(merged_df)

    if include_krita:
        if not dbr_df.empty:
            files_written.append(save_krita_csv(dbr_df, is_e621_df=False, output_base=base_str))
        if not e6_df.empty:
            files_written.append(save_krita_csv(e6_df, is_e621_df=True, output_base=base_str))

    return {"files_written": files_written, "row_counts": row_counts}
