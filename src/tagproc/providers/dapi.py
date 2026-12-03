"""Unified Gelbooru-family DAPI provider (Gelbooru, Rule34) with SQLite state."""

import asyncio
import html
import json
import os
import xml.etree.ElementTree as ET

import aiohttp
import pandas as pd

from tagproc import project_root
from tagproc.config import GELBOORU_BASE_URL
from tagproc.core.store import SnapshotStore
from tagproc.providers.base import ProviderCapabilities
from tagproc.providers.danbooru import RateLimiter

DAPI_URLS = {
    "gelbooru": GELBOORU_BASE_URL,
    "rule34": "https://api.rule34.xxx/index.php",
}


def unescape_tag(value):
    return html.unescape(value) if isinstance(value, str) else value


def parse_dapi_tags(raw_text: str) -> list[dict]:
    """Parse Gelbooru-family tag payload (JSON dict/list or XML fallback)."""
    stripped = raw_text.lstrip()
    if not stripped:
        return []
    if stripped.startswith("<"):
        root = ET.fromstring(stripped)
        items = []
        for elem in root.findall(".//tag"):
            items.append(
                {
                    "name": unescape_tag(elem.attrib.get("name", "")),
                    "count": int(elem.attrib.get("count", 0)),
                    "type": int(elem.attrib.get("type", 0)),
                }
            )
        return items

    payload = json.loads(stripped)
    if isinstance(payload, str):
        raise PermissionError(payload)
    tags = payload.get("tag", []) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
    for tag in tags:
        if isinstance(tag, dict) and "name" in tag:
            tag["name"] = unescape_tag(tag["name"])
    return tags


def _retry_after_seconds(headers, default_delay: float) -> float:
    raw = headers.get("Retry-After") if headers else None
    if raw is not None:
        try:
            return max(float(raw), default_delay)
        except (TypeError, ValueError):
            pass
    return default_delay


async def _fetch_dapi_page(session, base_url: str, pid: int, api_key: str, user_id: str, rate_limiter: RateLimiter):
    params = {"page": "dapi", "s": "tag", "q": "index", "json": "1", "limit": "100", "pid": str(pid)}
    if api_key and user_id:
        params["api_key"], params["user_id"] = api_key, user_id

    max_attempts = 6
    last_status = None
    for attempt in range(1, max_attempts + 1):
        try:
            await rate_limiter.wait()
            async with session.get(base_url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status in (401, 403):
                    return None, resp.status
                if resp.status == 429:
                    last_status = 429
                    if attempt < max_attempts:
                        delay = _retry_after_seconds(resp.headers, min(60.0, 5.0 * (2 ** (attempt - 1))))
                        if hasattr(rate_limiter, "penalize"):
                            await rate_limiter.penalize(delay)
                        await asyncio.sleep(delay)
                    continue
                resp.raise_for_status()
                text = await resp.text()
                return parse_dapi_tags(text), resp.status
        except PermissionError:
            raise
        except aiohttp.ClientResponseError as exc:
            last_status = exc.status
            if attempt < max_attempts:
                await asyncio.sleep(2 * attempt)
        except Exception:
            last_status = None
            if attempt < max_attempts:
                await asyncio.sleep(2 * attempt)
    return None, last_status


class DapiProvider:
    """Adapter for Gelbooru and Rule34 with transactional SQLite resume."""

    def __init__(self, site_name: str, base_url: str | None = None):
        key = site_name.strip().lower()
        self.name = key
        self.base_url = base_url or DAPI_URLS.get(key)
        if not self.base_url:
            raise ValueError(f"Unknown Gelbooru-family site '{site_name}'.")
        self.capabilities = ProviderCapabilities(
            supports_aliases=False,
            supports_implications=False,
            supports_raw_mode=False,
            supports_keyset=False,
        )

    async def fetch_tags_async(
        self,
        settings: dict,
        store: SnapshotStore | None = None,
        max_batches: int | None = None,
        on_progress=None,
    ) -> pd.DataFrame:
        env_prefix = self.name.upper()
        api_key = str(settings.get(f"{self.name}_api_key") or os.getenv(f"{env_prefix}_API_KEY", "")).strip()
        user_id = str(settings.get(f"{self.name}_user_id") or os.getenv(f"{env_prefix}_USER_ID", "")).strip()
        if not api_key or not user_id:
            raise RuntimeError(
                f"{self.name} requires API credentials. Set {env_prefix}_API_KEY and {env_prefix}_USER_ID "
                "(from your account options page) or enter them in the wizard."
            )
        rate_limiter = RateLimiter(1.0 if self.name == "rule34" else 0.5)

        owned_store = False
        if store is None:
            staging = project_root() / "output" / "snapshots" / f"staging_{self.name}.sqlite"
            store = SnapshotStore(staging)
            owned_store = True

        try:
            state_key = f"dapi:{self.name}"
            saved = store.get_scrape_state(state_key)
            current_pid = int(saved["cursor"]) if saved else 0
            batch_size = 5
            batches_done = 0
            items_fetched = 0

            timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                while max_batches is None or batches_done < max_batches:
                    tasks = [
                        _fetch_dapi_page(session, self.base_url, current_pid + i, api_key, user_id, rate_limiter)
                        for i in range(batch_size)
                    ]
                    results = await asyncio.gather(*tasks)

                    batch_rows = []
                    finished = False
                    for i, (tags, status) in enumerate(results):
                        if tags is None:
                            if status in (401, 403):
                                raise RuntimeError(
                                    f"{self.name} rejected authentication (HTTP {status}). "
                                    f"Check {env_prefix}_API_KEY and {env_prefix}_USER_ID."
                                )
                            raise RuntimeError(
                                f"{self.name} scrape failed at PID {current_pid + i} (status={status}); SQLite cursor preserved at {current_pid}."
                            )
                        if not tags:
                            finished = True
                        else:
                            batch_rows.extend(tags)

                    if batch_rows:
                        batch_df = pd.DataFrame(batch_rows)
                        batch_df["name"] = batch_df["name"].map(unescape_tag)
                        batch_df["count"] = pd.to_numeric(batch_df["count"], errors="coerce").fillna(0).astype(int)
                        batch_df["type"] = pd.to_numeric(batch_df["type"], errors="coerce").fillna(0).astype(int)
                        batch_df = batch_df.rename(columns={"count": "post_count", "type": "category"})
                        store.upsert_tags(self.name, batch_df[["name", "category", "post_count"]], kind="dapi", rebuild_fts=False)
                        items_fetched += len(batch_rows)
                        current_pid += batch_size
                        store.set_scrape_state(state_key, str(current_pid))

                    batches_done += 1
                    if on_progress is not None:
                        on_progress(self.name, current_pid, items_fetched)
                    if finished:
                        store.clear_scrape_state(state_key)
                        break

            store.rebuild_fts()

            min_thresh = int(settings.get("min_post_thresh", 0))
            df = store.load_tags_df(source=self.name, min_post_thresh=min_thresh)
            if df.empty:
                return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])
            df = df[df["category"] != 6]
            return df[["name", "category", "post_count", "aliases"]].reset_index(drop=True)
        finally:
            if owned_store:
                store.close()

    def fetch_tags(self, settings: dict, on_progress=None) -> pd.DataFrame:
        return asyncio.run(self.fetch_tags_async(settings, on_progress=on_progress))
