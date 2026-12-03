"""Tag alias, merge, blacklist, and sanitization helpers."""

import json
from pathlib import Path

import pandas as pd

from tagproc import project_root


def add_aliases(df1: pd.DataFrame, df2: pd.DataFrame) -> pd.DataFrame:
    """Match consequent_name in df2 with names in df1 and attach deduplicated aliases."""
    df2 = df2.copy()
    df2["antecedent_name"] = df2["antecedent_name"].fillna("").astype(str).str.strip()
    df2 = df2[df2["antecedent_name"] != ""]

    aliases = (
        df2.groupby("consequent_name")["antecedent_name"]
        .apply(lambda x: ",".join(dict.fromkeys(x)))
        .reset_index()
    )

    df1 = df1.merge(aliases, how="left", left_on="name", right_on="consequent_name")
    df1["aliases"] = df1["antecedent_name"].fillna("")
    return df1.drop(columns=["consequent_name", "antecedent_name"])


def merge_tags(dbr_df: pd.DataFrame, e621_df: pd.DataFrame, merge_mode: int) -> pd.DataFrame:
    """Merge Danbooru and e621 tag tables using legacy +7 e621 category offset."""
    dbr_df = dbr_df.drop_duplicates(subset=["name"], keep="first").copy()
    e621_df = e621_df.drop_duplicates(subset=["name"], keep="first").copy()
    e621_df["category"] += 7

    if merge_mode == 2:
        dbr_df["post_count"] = 0

    merged_df = pd.concat([dbr_df, e621_df], ignore_index=True)

    if merge_mode == 1:
        post_count_agg = "first"
    elif merge_mode == 2:
        post_count_agg = "max"
    elif merge_mode == 3:
        post_count_agg = "sum"
    else:
        raise ValueError(f"Invalid merge_mode: {merge_mode}")

    result_df = merged_df.groupby("name", as_index=False).agg(
        {
            "category": "first",
            "post_count": post_count_agg,
            "aliases": lambda x: ",".join(
                sorted({item.strip() for val in x.dropna() for item in val.split(",") if item.strip()})
            ),
        }
    )

    return prune_alias_collisions(result_df.sort_values(by="post_count", ascending=False))


def filter_blacklisted(df: pd.DataFrame, blacklist_path: Path | None = None) -> pd.DataFrame:
    """Remove meta/junk tags listed in blacklist.json."""
    target_path = blacklist_path or (project_root() / "blacklist.json")
    with open(target_path, "r", encoding="utf-8") as f:
        blacklisted_tags_data = json.load(f)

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
    df["aliases"] = df["aliases"].fillna("")
    all_tags = set(df["name"].astype(str).str.strip())

    def remove_duplicate_tags(row):
        tags = row["aliases"].strip()
        if not tags:
            return tags
        tag_list = [tag.strip() for tag in tags.split(",")]
        filtered_tags = [tag for tag in tag_list if tag and tag not in all_tags]
        return ",".join(filtered_tags)

    df["aliases"] = df.apply(remove_duplicate_tags, axis=1)
    return df


def merge_multi_tags(source_dfs: dict[str, pd.DataFrame], merge_mode: str = "sum") -> pd.DataFrame:
    """Merge 2+ source tag DataFrames, preserving legacy +7 e621 offset when applicable."""
    if set(source_dfs) == {"danbooru", "e621"} and merge_mode in ("danbooru", "e621", "sum"):
        mode_int = {"danbooru": 1, "e621": 2, "sum": 3}[merge_mode]
        return merge_tags(source_dfs["danbooru"], source_dfs["e621"], mode_int)

    frames: list[pd.DataFrame] = []
    for src, df in source_dfs.items():
        part = df.drop_duplicates(subset=["name"], keep="first").copy()
        if src == "e621":
            part["category"] = part["category"] + 7
        frames.append(part)

    if not frames:
        return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])

    combined = pd.concat(frames, ignore_index=True)
    agg_map = {"sum": "sum", "first": "first", "max": "max"}
    if merge_mode not in agg_map:
        raise ValueError(f"Invalid merge_mode '{merge_mode}'. Expected sum, first, or max.")

    result = combined.groupby("name", as_index=False).agg(
        {
            "category": "first",
            "post_count": agg_map[merge_mode],
            "aliases": lambda x: ",".join(
                sorted({item.strip() for val in x.dropna() for item in str(val).split(",") if item.strip()})
            ),
        }
    )
    return prune_alias_collisions(result.sort_values(by="post_count", ascending=False))
