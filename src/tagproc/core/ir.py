"""Canonical Tag Intermediate Representation (IR) and category normalization."""

import pandas as pd

CANONICAL_CATEGORIES = (
    "general",
    "artist",
    "contributor",
    "copyright",
    "character",
    "species",
    "meta",
    "lore",
    "invalid",
    "deprecated",
)

_BOORU_BASE_CATS = {
    0: "general",
    1: "artist",
    3: "copyright",
    4: "character",
    5: "meta",
    6: "invalid",
}

_E621_CATS = {
    0: "general",
    1: "artist",
    2: "contributor",
    3: "copyright",
    4: "character",
    5: "species",
    6: "invalid",
    7: "meta",
    8: "lore",
}

SOURCE_CATEGORY_MAPS: dict[str, dict[int, str]] = {
    "danbooru": _BOORU_BASE_CATS,
    "e621": _E621_CATS,
    "gelbooru": _BOORU_BASE_CATS,
    "rule34": _BOORU_BASE_CATS,
    "safebooru": _BOORU_BASE_CATS,
    "yandere": _BOORU_BASE_CATS,
    "konachan": _BOORU_BASE_CATS,
}

_REVERSE_MAPS: dict[str, dict[str, int]] = {
    src: {cat_name: cat_id for cat_id, cat_name in mapping.items()}
    for src, mapping in SOURCE_CATEGORY_MAPS.items()
}


def to_canonical_cat(source: str, raw_category: int | str) -> str:
    """Map a provider-specific integer category to a canonical category name."""
    if isinstance(raw_category, str) and raw_category.strip().lower() in CANONICAL_CATEGORIES:
        return raw_category.strip().lower()
    mapping = SOURCE_CATEGORY_MAPS.get(source.strip().lower(), _BOORU_BASE_CATS)
    try:
        cat_int = int(raw_category)
    except (TypeError, ValueError):
        return "general"
    return mapping.get(cat_int, "general")


def from_canonical_cat(source: str, canonical: str, legacy_merged: bool = False) -> int:
    """Map a canonical category name back to a provider integer (with optional +7 e621 offset)."""
    src = source.strip().lower()
    reverse = _REVERSE_MAPS.get(src, _REVERSE_MAPS["danbooru"])
    cat_id = reverse.get(canonical.strip().lower(), 0)
    if legacy_merged and src == "e621":
        cat_id += 7
    return cat_id


def normalize_tags(df: pd.DataFrame, source: str) -> pd.DataFrame:
    """Normalize a provider DataFrame into the canonical tag IR columns."""
    if df.empty:
        return pd.DataFrame(
            columns=["source", "name", "canonical_category", "raw_category", "post_count", "aliases", "deprecated"]
        )

    out = df.copy()
    if "raw_category" not in out.columns:
        out["raw_category"] = pd.to_numeric(out["category"], errors="coerce").fillna(0).astype(int)
    if "canonical_category" not in out.columns:
        out["canonical_category"] = out["raw_category"].map(lambda c: to_canonical_cat(source, c))
    if "aliases" not in out.columns:
        out["aliases"] = ""
    if "deprecated" not in out.columns:
        out["deprecated"] = 0

    out["source"] = source.strip().lower()
    out["name"] = out["name"].astype(str)
    out["post_count"] = pd.to_numeric(out["post_count"], errors="coerce").fillna(0).astype(int)
    out["aliases"] = out["aliases"].fillna("").astype(str)
    out["deprecated"] = pd.to_numeric(out["deprecated"], errors="coerce").fillna(0).astype(int)

    return out[["source", "name", "canonical_category", "raw_category", "post_count", "aliases", "deprecated"]]
