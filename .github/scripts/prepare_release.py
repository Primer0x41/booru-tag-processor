"""Prepare sanitized build_summary.json and user-facing release_notes.md for GitHub Releases."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

DATASET_ORDER = ("danbooru", "e621", "merged", "krita_danbooru", "krita_e621")

DATASET_LABELS = {
    "danbooru": "🏷️ Danbooru",
    "e621": "🐾 e621",
    "merged": "🔀 Merged (Danbooru + e621)",
    "krita_danbooru": "🎨 Krita (Danbooru)",
    "krita_e621": "🎨 Krita (e621)",
}


def _github_asset_name(filename: str) -> str:
    """Return the asset filename as GitHub Releases stores it (spaces become dots)."""
    return filename.replace(" ", ".")


def _infer_dataset_key(filename: str, kind: str) -> str:
    """Map an output filename and kind to its canonical dataset key."""
    lower = filename.lower()
    if kind == "krita":
        if "e621" in lower:
            return "krita_e621"
        if "danbooru" in lower:
            return "krita_danbooru"
    if "merged" in lower:
        return "merged"
    if lower.startswith("danbooru"):
        return "danbooru"
    if lower.startswith("e621"):
        return "e621"
    return Path(filename).stem


def sanitize_summary(raw: dict[str, Any], tag: str) -> dict[str, Any]:
    """Strip runner-specific paths and empty fields into a clean release summary."""
    raw_counts = raw.get("row_counts") or {}
    raw_stats = raw.get("dataset_stats") or {}

    tag_counts: dict[str, int] = {}
    dataset_stats: dict[str, dict[str, int]] = {}

    ordered_keys = [k for k in DATASET_ORDER if k in raw_counts or k in raw_stats]
    for k in raw_counts:
        if k not in ordered_keys:
            ordered_keys.append(k)

    for key in ordered_keys:
        stats = raw_stats.get(key) or {}
        count = int(stats.get("final_rows", raw_counts.get(key, 0)))
        tag_counts[key] = count
        dataset_stats[key] = {
            "tags": count,
            "with_aliases": int(stats.get("with_aliases", 0)),
            "filtered_removed": int(stats.get("filtered_removed", 0)),
        }

    artifacts: list[dict[str, Any]] = []
    for item in raw.get("file_details") or []:
        filename = Path(str(item.get("path", ""))).name
        if not filename:
            continue
        kind = str(item.get("kind", "csv"))
        dataset = _infer_dataset_key(filename, kind)
        tags = item.get("rows")
        if tags is None and dataset in tag_counts:
            tags = tag_counts[dataset]
        entry: dict[str, Any] = {
            "dataset": dataset,
            "filename": filename,
            "asset_name": _github_asset_name(filename),
            "kind": kind,
            "size_bytes": int(item.get("size_bytes", 0) or 0),
        }
        if isinstance(tags, int):
            entry["tags"] = tags
        artifacts.append(entry)

    opts = raw.get("build_options") or {}
    clean_opts = {
        "min_posts": int(opts.get("min_posts", 0)),
        "merge_mode": str(opts.get("merge_mode", "sum")),
        "aliases": bool(opts.get("aliases", True)),
        "exclude_categories": list(opts.get("exclude_categories") or []),
    }

    return {
        "tag": tag,
        "build_options": clean_opts,
        "tag_counts": tag_counts,
        "dataset_stats": dataset_stats,
        "artifacts": artifacts,
        "duration_seconds": raw.get("duration_seconds", 0),
    }


def render_release_notes(summary: dict[str, Any], prev_summary: dict[str, Any] | None = None) -> str:
    """Render user-facing GitHub release notes from sanitized summary data."""
    tag = summary.get("tag", "")
    opts = summary.get("build_options") or {}
    tag_counts = summary.get("tag_counts") or {}
    dataset_stats = summary.get("dataset_stats") or {}

    artifact_by_dataset: dict[str, dict[str, Any]] = {}
    for art in summary.get("artifacts") or []:
        ds = art.get("dataset")
        if ds and ds not in artifact_by_dataset:
            artifact_by_dataset[ds] = art

    prev_counts: dict[str, int] = {}
    if prev_summary:
        prev_counts = dict(prev_summary.get("tag_counts") or prev_summary.get("row_counts") or {})
    has_prev = bool(prev_counts)

    min_posts = opts.get("min_posts", 25)
    merge_mode = opts.get("merge_mode", "sum")
    aliases_included = opts.get("aliases", True)
    aliases_str = "included" if aliases_included else "excluded"
    aliases_color = "brightgreen" if aliases_included else "lightgrey"

    badges = " ".join([
        f"![min_posts](https://img.shields.io/badge/min__posts-%3E%3D%20{min_posts}-blue?style=flat-square)",
        f"![merge](https://img.shields.io/badge/merge-{merge_mode}-purple?style=flat-square)",
        f"![aliases](https://img.shields.io/badge/aliases-{aliases_str}-{aliases_color}?style=flat-square)",
    ])

    lines = [
        f"Monthly tag autocomplete lists built from Danbooru and e621 (`{tag}`).",
        "",
        badges,
        "",
        "## 📊 Tag Counts",
        "",
    ]

    if has_prev:
        lines.append("| Dataset | Asset | Tags | With Aliases | Δ vs Previous |")
        lines.append("| --- | --- | ---: | ---: | ---: |")
    else:
        lines.append("| Dataset | Asset | Tags | With Aliases |")
        lines.append("| --- | --- | ---: | ---: |")

    for key, count in tag_counts.items():
        label = DATASET_LABELS.get(key, key)
        art = artifact_by_dataset.get(key, {})
        asset_name = art.get("asset_name", "—")
        asset_col = f"`{asset_name}`" if asset_name != "—" else "—"
        with_aliases = (dataset_stats.get(key) or {}).get("with_aliases", 0)

        row = f"| {label} | {asset_col} | {count:,} | {with_aliases:,} |"
        if has_prev:
            if key in prev_counts:
                delta = count - prev_counts[key]
                delta_str = f"{delta:+,}" if delta != 0 else "0"
            else:
                delta_str = "new"
            row += f" {delta_str} |"
        lines.append(row)

    danbooru_asset = artifact_by_dataset.get("danbooru", {}).get("asset_name", f"danbooru_{tag}.csv")
    e621_asset = artifact_by_dataset.get("e621", {}).get("asset_name", f"e621_{tag}.csv")
    merged_asset = artifact_by_dataset.get("merged", {}).get("asset_name", f"danbooru_e621_merged_{tag}.csv")
    krita_dbr_asset = artifact_by_dataset.get("krita_danbooru", {}).get("asset_name", "Danbooru.NSFW.csv")
    krita_e6_asset = artifact_by_dataset.get("krita_e621", {}).get("asset_name", "e621.NSFW.csv")

    lines.extend([
        "",
        "## 📥 Which File Should I Download?",
        "",
        f"- **A1111 / Forge / reForge / ComfyUI:** Use `{merged_asset}` for combined Danbooru + e621 tags, or `{danbooru_asset}` / `{e621_asset}` for a single site.",
        f"- **Krita AI Diffusion:** Use `{krita_dbr_asset}` and/or `{krita_e6_asset}`.",
        "",
        "> [!TIP]",
        "> GitHub replaces spaces with dots in release asset filenames. Rename `Danbooru.NSFW.csv` / `e621.NSFW.csv` back to `Danbooru NSFW.csv` / `e621 NSFW.csv` if Krita expects spaces.",
    ])

    return "\n".join(lines) + "\n"


def main() -> None:
    """CLI entrypoint for CI release preparation."""
    parser = argparse.ArgumentParser(description="Prepare sanitized build_summary.json and release_notes.md.")
    parser.add_argument("--tag", required=True, help="Release tag (e.g. YYYY-MM-DD).")
    parser.add_argument("--raw", required=True, type=Path, help="Raw JSON summary from tagproc run --json-summary.")
    parser.add_argument("--prev", type=Path, default=None, help="Optional previous release build_summary.json.")
    parser.add_argument("--out-summary", required=True, type=Path, help="Output sanitized build_summary.json path.")
    parser.add_argument("--out-notes", required=True, type=Path, help="Output release_notes.md path.")
    args = parser.parse_args()

    raw_data = json.loads(args.raw.read_text(encoding="utf-8"))
    prev_data = None
    if args.prev and args.prev.is_file():
        prev_text = args.prev.read_text(encoding="utf-8").strip()
        if prev_text:
            prev_data = json.loads(prev_text)

    summary = sanitize_summary(raw_data, tag=args.tag)
    notes = render_release_notes(summary, prev_summary=prev_data)

    args.out_summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    args.out_notes.write_text(notes, encoding="utf-8")


if __name__ == "__main__":
    main()
