"""e621 db_exports tag and alias provider."""

import io

import pandas as pd
import requests

from tagproc.config import E621_BASE_URL, E621_HEADERS, E621_TAG_GROUPS_INDEX_ID
from tagproc.core.merge import add_aliases
from tagproc.providers.base import ProviderCapabilities
from tagproc.providers.dtext import extract_wiki_links, parse_wiki_tag_group


def fetch_export_info(base_url: str, target: str) -> dict:
    target_names = {
        "aliases": "tag_aliases",
        "implications": "tag_implications",
        "tags": "tags",
        "wiki_pages": "wiki_pages",
    }

    if target not in target_names:
        raise ValueError(f'Invalid target specified: "{target}". Valid targets are: {list(target_names.keys())}')

    response = requests.get(base_url, headers=E621_HEADERS, timeout=60)
    response.raise_for_status()

    exports = response.json()
    wanted_name = target_names[target]

    for export in exports:
        if export["name"] == wanted_name:
            return {"url": export["url"]}

    raise ValueError(f'No export found for target "{target}".')


def download_gz_csv(url: str, on_progress=None, target_name: str = "tags") -> pd.DataFrame:
    """Download a gzipped e621 CSV export and parse it preserving literal 'null'/'none' tags."""
    if on_progress is None:
        print(f"(E621) Downloading file from {url}...")
        response = requests.get(url, headers=E621_HEADERS, timeout=60)
        response.raise_for_status()
        return pd.read_csv(io.BytesIO(response.content), compression="gzip", keep_default_na=False, low_memory=False)

    buf = io.BytesIO()
    with requests.get(url, headers=E621_HEADERS, stream=True, timeout=60) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length", 0) or 0)
        downloaded = 0
        for chunk in response.iter_content(chunk_size=65536):
            if chunk:
                buf.write(chunk)
                downloaded += len(chunk)
                on_progress(target_name, downloaded, total)
    buf.seek(0)
    return pd.read_csv(buf, compression="gzip", keep_default_na=False, low_memory=False)


def fetch_aliases(settings: dict, on_progress=None) -> pd.DataFrame:
    """Filter by status and keep only antecedent/consequent names."""
    info = fetch_export_info(E621_BASE_URL, target="aliases")
    df = download_gz_csv(info["url"], on_progress=on_progress, target_name="e621_aliases")

    if settings["e6_incl_deleted_alias"] == "n" and settings["e6_incl_pending_alias"] == "n":
        df = df[df["status"] == "active"]
    elif settings["e6_incl_deleted_alias"] == "n":
        df = df[df["status"] != "deleted"]
    elif settings["e6_incl_pending_alias"] == "n":
        df = df[df["status"] != "pending"]

    return df[["antecedent_name", "consequent_name"]]


def fetch_implications(settings: dict, on_progress=None) -> pd.DataFrame:
    """Download e621 tag_implications dump and keep active implications."""
    info = fetch_export_info(E621_BASE_URL, target="implications")
    df = download_gz_csv(info["url"], on_progress=on_progress, target_name="e621_implications")
    if "status" in df.columns:
        df = df[df["status"] == "active"]
    else:
        df["status"] = "active"
    return df[["antecedent_name", "consequent_name", "status"]].drop_duplicates()


def fetch_tags(settings: dict, on_progress=None) -> pd.DataFrame:
    """Remove unused columns, sort by post_count, and filter by minimum post count."""
    info = fetch_export_info(E621_BASE_URL, target="tags")
    df = download_gz_csv(info["url"], on_progress=on_progress, target_name="e621_tags")

    df = df[["name", "category", "post_count"]].copy()
    df["category"] = pd.to_numeric(df["category"], errors="coerce").fillna(0).astype(int)
    df["post_count"] = pd.to_numeric(df["post_count"], errors="coerce").fillna(0).astype(int)
    df = df[df["category"] != 6]
    df = df.sort_values(by="post_count", ascending=False).drop_duplicates(subset=["name"], keep="first")
    df = df[df["post_count"] >= settings["min_post_thresh"]]
    if df.empty:
        df["aliases"] = ""
        return df

    if settings["incl_aliases"] == "y":
        alias_df = fetch_aliases(settings, on_progress=on_progress)
        return add_aliases(df, alias_df)

    df["aliases"] = ""
    return df


def fetch_tag_groups(settings: dict, on_progress=None) -> pd.DataFrame:
    """Download e621 wiki_pages export and extract tag_groups from page 1671 + linked pages."""
    info = fetch_export_info(E621_BASE_URL, target="wiki_pages")
    df = download_gz_csv(info["url"], on_progress=on_progress, target_name="e621_wiki_pages")
    if df.empty or "body" not in df.columns:
        return pd.DataFrame(columns=["group_name", "section", "tag_name"])

    if "is_deleted" in df.columns:
        df = df[df["is_deleted"].astype(str).str.lower().isin(("false", "f", "0", ""))]

    id_series = df["id"] if "id" in df.columns else pd.Series(0, index=df.index)
    df["id_num"] = pd.to_numeric(id_series, errors="coerce").fillna(0).astype(int)
    df["title_norm"] = df["title"].astype(str).str.strip().str.lower().str.replace(" ", "_", regex=False)

    index_rows = df[df["id_num"] == E621_TAG_GROUPS_INDEX_ID]
    if index_rows.empty:
        index_rows = df[df["title_norm"].isin(("e621:tag_groups", "tag_groups"))]
    if index_rows.empty:
        return pd.DataFrame(columns=["group_name", "section", "tag_name"])

    linked_titles = extract_wiki_links(str(index_rows.iloc[0]["body"]))
    if not linked_titles:
        return pd.DataFrame(columns=["group_name", "section", "tag_name"])

    by_title = dict(zip(df["title_norm"], df["body"]))
    rows: list[dict[str, str]] = []
    for title in linked_titles:
        body = by_title.get(title)
        if not body:
            continue
        group_name = title.split(":", 1)[-1] if ":" in title else title
        for section, tag_name in parse_wiki_tag_group(str(body)):
            rows.append({"group_name": group_name, "section": section, "tag_name": tag_name})

    if not rows:
        return pd.DataFrame(columns=["group_name", "section", "tag_name"])
    return pd.DataFrame(rows).drop_duplicates()


class E621Provider:
    name = "e621"
    capabilities = ProviderCapabilities(
        supports_implications=True,
        supports_tag_groups=True,
    )

    def fetch_tags(self, settings: dict, on_progress=None) -> pd.DataFrame:
        return fetch_tags(settings, on_progress=on_progress)
