"""Tag alias, merge, blacklist, and sanitization helpers."""

from collections import defaultdict
from importlib import resources
import json
from pathlib import Path

import pandas as pd

from tagproc import project_root
from tagproc.config import MERGE_ID_TO_NAME


def add_aliases(df1: pd.DataFrame, df2: pd.DataFrame) -> pd.DataFrame:
    """Match consequent_name in df2 with names in df1 and attach deduplicated aliases."""
    out = df1.copy()
    if out.empty or df2.empty:
        out["aliases"] = ""
        return out

    alias_map: dict[str, list[str]] = defaultdict(list)
    seen_pairs: set[tuple[str, str]] = set()
    for ant_raw, con_raw in zip(df2["antecedent_name"], df2["consequent_name"]):
        ant = "" if ant_raw is None or (isinstance(ant_raw, float) and pd.isna(ant_raw)) else str(ant_raw).strip()
        con = "" if con_raw is None or (isinstance(con_raw, float) and pd.isna(con_raw)) else str(con_raw).strip()
        if not ant or not con:
            continue
        pair = (con, ant)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            alias_map[con].append(ant)

    out["aliases"] = [",".join(alias_map.get(str(n), ())) for n in out["name"]]
    return out


def merge_tags(dbr_df: pd.DataFrame, e621_df: pd.DataFrame, merge_mode: int) -> pd.DataFrame:
    """Merge Danbooru and e621 tag tables using legacy +7 e621 category offset."""
    if merge_mode not in MERGE_ID_TO_NAME:
        raise ValueError(f"Invalid merge_mode: {merge_mode}")
    return merge_multi_tags({"danbooru": dbr_df, "e621": e621_df}, merge_mode=MERGE_ID_TO_NAME[merge_mode])


def filter_blacklisted(df: pd.DataFrame, blacklist_path: Path | None = None) -> pd.DataFrame:
    """Remove meta/junk tags listed in blacklist.json."""
    if blacklist_path is not None:
        blacklisted_tags_data = json.loads(Path(blacklist_path).read_text(encoding="utf-8"))
    else:
        local_path = project_root() / "blacklist.json"
        if local_path.is_file():
            blacklisted_tags_data = json.loads(local_path.read_text(encoding="utf-8"))
        else:
            pkg_file = resources.files("tagproc").joinpath("blacklist.json")
            if pkg_file.is_file():
                blacklisted_tags_data = json.loads(pkg_file.read_text(encoding="utf-8"))
            else:
                repo_fallback = Path(__file__).resolve().parents[3] / "blacklist.json"
                blacklisted_tags_data = json.loads(repo_fallback.read_text(encoding="utf-8"))

    blacklisted_tags = {
        tag
        for tags in blacklisted_tags_data.values()
        if isinstance(tags, list)
        for tag in tags
    }
    return df[~df["name"].isin(blacklisted_tags)]


def prune_alias_collisions(df: pd.DataFrame) -> pd.DataFrame:
    """Remove aliases that already exist as canonical tags in the name column."""
    df = df.copy()
    aliases_col = df["aliases"].fillna("").astype(str)
    all_tags = set(df["name"].astype(str).str.strip())

    def _clean(raw: str) -> str:
        text = raw.strip()
        if not text:
            return ""
        return ",".join(t for t in (part.strip() for part in text.split(",")) if t and t not in all_tags)

    df["aliases"] = [_clean(val) for val in aliases_col]
    return df


def merge_multi_tags(source_dfs: dict[str, pd.DataFrame], merge_mode: str = "sum") -> pd.DataFrame:
    """Merge 2+ source tag DataFrames, preserving legacy +7 e621 offset when applicable."""
    agg_map = {"sum": "sum", "first": "first", "max": "max", "danbooru": "first", "e621": "max"}
    if merge_mode not in agg_map:
        raise ValueError(f"Invalid merge_mode '{merge_mode}'. Expected sum, first, max, danbooru, or e621.")

    ordered_sources = list(source_dfs.keys())
    if merge_mode != "first" and "danbooru" in source_dfs:
        ordered_sources = ["danbooru", *[s for s in ordered_sources if s != "danbooru"]]

    frames: list[pd.DataFrame] = []
    for src in ordered_sources:
        part = source_dfs[src].drop_duplicates(subset=["name"], keep="first").copy()
        if src == "e621":
            part["category"] = part["category"] + 7
        elif merge_mode == "e621" and src == "danbooru":
            part["post_count"] = 0
        frames.append(part)

    if not frames:
        return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])

    combined = pd.concat(frames, ignore_index=True)
    alias_sets: dict[str, set[str]] = defaultdict(set)
    if "aliases" in combined.columns:
        for tag_name, raw_aliases in zip(combined["name"], combined["aliases"]):
            if raw_aliases is None or (isinstance(raw_aliases, float) and pd.isna(raw_aliases)):
                continue
            text = str(raw_aliases).strip()
            if not text:
                continue
            bucket = alias_sets[str(tag_name)]
            for item in text.split(","):
                cleaned = item.strip()
                if cleaned:
                    bucket.add(cleaned)

    result = combined.groupby("name", as_index=False).agg(
        {
            "category": "first",
            "post_count": agg_map[merge_mode],
        }
    )
    result["aliases"] = [",".join(sorted(alias_sets.get(str(n), ()))) for n in result["name"]]
    return prune_alias_collisions(result.sort_values(by="post_count", ascending=False))
