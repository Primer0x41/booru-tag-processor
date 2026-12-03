"""e621 db_exports tag and alias provider."""

import io

import pandas as pd
import requests

from tagproc.config import E621_BASE_URL, E621_HEADERS
from tagproc.core.merge import add_aliases
from tagproc.providers.base import ProviderCapabilities


def fetch_export_info(base_url: str, target: str) -> dict:
    target_names = {
        "artists": "artists",
        "bulk_update_requests": "bulk_update_requests",
        "pools": "pools",
        "posts": "posts",
        "aliases": "tag_aliases",
        "implications": "tag_implications",
        "tags": "tags",
        "wiki_pages": "wiki_pages",
        "post_replacements": "post_replacements",
        "post_versions": "post_versions",
    }

    if target not in target_names:
        raise ValueError(f'Invalid target specified: "{target}". Valid targets are: {list(target_names.keys())}')

    response = requests.get(base_url, headers=E621_HEADERS, timeout=60)
    response.raise_for_status()

    exports = response.json()
    wanted_name = target_names[target]

    for export in exports:
        if export["name"] == wanted_name:
            updated_at = export["updated_at"]
            date_part, time_part = updated_at.split("T", 1)
            time_part = time_part.split(".", 1)[0].replace(":", "-")
            return {
                "url": export["url"],
                "filename": export["file_name"],
                "date": date_part,
                "time": time_part,
            }

    raise ValueError(f'No export found for target "{target}".')


def download_gz_csv(url: str, on_progress=None, target_name: str = "tags") -> pd.DataFrame:
    """Download a gzipped e621 CSV export and parse it preserving literal 'null'/'none' tags."""
    if on_progress is None:
        print(f"(E621) Downloading file from {url}...")
        response = requests.get(url, headers=E621_HEADERS, timeout=60)
        response.raise_for_status()
        return pd.read_csv(io.BytesIO(response.content), compression="gzip", keep_default_na=False)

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
    return pd.read_csv(buf, compression="gzip", keep_default_na=False)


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

    if settings["incl_aliases"] == "y":
        alias_df = fetch_aliases(settings, on_progress=on_progress)
        return add_aliases(df, alias_df)

    df["aliases"] = ""
    return df


class E621Provider:
    name = "e621"
    capabilities = ProviderCapabilities(
        supports_aliases=True,
        supports_implications=True,
        supports_raw_mode=True,
        supports_keyset=False,
    )

    def fetch_tags(self, settings: dict) -> pd.DataFrame:
        return fetch_tags(settings)
