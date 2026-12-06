"""Unified Gelbooru-family DAPI provider (Gelbooru, Rule34) with SQLite state."""

import asyncio
import html
import inspect
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import aiohttp
import pandas as pd

from tagproc import project_root
from tagproc.config import GELBOORU_BASE_URL, default_output_dir
from tagproc.core.store import SnapshotStore
from tagproc.log import get_logger
from tagproc.providers.base import ProviderCapabilities
from tagproc.providers.danbooru import RateLimiter, retry_after_seconds

logger = get_logger(__name__)

DAPI_URLS = {
    "gelbooru": GELBOORU_BASE_URL,
    "rule34": "https://api.rule34.xxx/index.php",
}

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def unescape_tag(value):
    return html.unescape(value) if isinstance(value, str) else value


def parse_dapi_tags(raw_text: str) -> list[dict]:
    """Parse Gelbooru-family tag payload (JSON dict/list or XML fallback)."""
    stripped = raw_text.lstrip()
    if not stripped:
        return []
    if stripped.startswith("<"):
        root = ET.fromstring(_ILLEGAL_XML_RE.sub("", stripped))
        if root.tag != "tags":
            raise RuntimeError(f"Unexpected DAPI XML root <{root.tag}>")
        items = []
        for elem in root.findall(".//tag"):
            items.append(
                {
                    "name": unescape_tag(elem.attrib.get("name", "")),
                    "count": int(elem.attrib.get("count") or 0),
                    "type": int(elem.attrib.get("type") or 0),
                }
            )
        return items

    payload = json.loads(stripped)
    if isinstance(payload, str):
        raise PermissionError(payload)
    if isinstance(payload, dict):
        if "tag" not in payload and (
            payload.get("success") is False or "error" in payload or "message" in payload
        ):
            detail = payload.get("message") or payload.get("error") or str(payload)
            raise RuntimeError(f"DAPI error response: {detail}")
        tags = payload.get("tag", [])
    elif isinstance(payload, list):
        tags = payload
    else:
        tags = []
    for tag in tags:
        if isinstance(tag, dict) and "name" in tag:
            tag["name"] = unescape_tag(tag["name"])
    return tags


async def _fetch_dapi_page(
    session,
    base_url: str,
    pid: int,
    api_key: str,
    user_id: str,
    rate_limiter: RateLimiter,
    *,
    error_sink: list[str] | None = None,
):
    params = {"page": "dapi", "s": "tag", "q": "index", "json": "1", "limit": "100", "pid": str(pid)}
    if api_key and user_id:
        params["api_key"], params["user_id"] = api_key, user_id

    max_attempts = 8
    last_status = None
    last_error: str | None = None
    for attempt in range(1, max_attempts + 1):
        retry_delay = min(60.0, 5.0 * (2 ** (attempt - 1)))
        try:
            await rate_limiter.wait()
            async with session.get(base_url, params=params, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status in (401, 403):
                    return None, resp.status
                if resp.status == 429:
                    last_status = 429
                    last_error = "HTTP 429 Too Many Requests"
                    retry_delay = retry_after_seconds(resp.headers, retry_delay)
                else:
                    resp.raise_for_status()
                    text = await resp.text()
                    return parse_dapi_tags(text), resp.status
        except PermissionError:
            raise
        except aiohttp.ClientResponseError as exc:
            last_status = exc.status
            last_error = f"ClientResponseError({exc.status}): {exc.message}"
        except Exception as exc:
            last_status = None
            last_error = f"{type(exc).__name__}: {exc}"

        if attempt < max_attempts:
            logger.warning(
                "DAPI fetch retry %d/%d for %s pid=%d (%s); sleeping %.1fs",
                attempt,
                max_attempts,
                base_url,
                pid,
                last_error or f"status={last_status}",
                retry_delay,
            )
            if rate_limiter is not None and hasattr(rate_limiter, "penalize"):
                await rate_limiter.penalize(retry_delay)
            else:
                await asyncio.sleep(retry_delay)

    logger.error(
        "DAPI fetch exhausted %d attempts for %s pid=%d (status=%s, error=%s)",
        max_attempts,
        base_url,
        pid,
        last_status,
        last_error,
    )
    if error_sink is not None and last_error:
        error_sink.append(last_error)
    return None, last_status


class DapiProvider:
    """Adapter for Gelbooru and Rule34 with transactional SQLite resume."""

    def __init__(self, site_name: str, base_url: str | None = None):
        key = site_name.strip().lower()
        self.name = key
        self.base_url = base_url or DAPI_URLS.get(key)
        if not self.base_url:
            raise ValueError(f"Unknown Gelbooru-family site '{site_name}'.")
        self.capabilities = ProviderCapabilities()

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
        staging = None
        completed_ok = False
        if store is None:
            base_dir = default_output_dir(settings.get("output_dir"), root=project_root())
            staging = base_dir / "snapshots" / f"staging_{self.name}.sqlite"
            store = SnapshotStore(staging)
            owned_store = True

        try:
            state_key = f"dapi:{self.name}"
            saved = store.get_scrape_state(state_key)
            current_pid = int(saved["cursor"]) if saved else 0
            batch_size = 5
            batches_done = 0
            items_fetched = 0

            supports_error_sink = "error_sink" in inspect.signature(_fetch_dapi_page).parameters
            timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                while max_batches is None or batches_done < max_batches:
                    error_sinks: list[list[str]] = [[] for _ in range(batch_size)]
                    tasks = [
                        _fetch_dapi_page(
                            session,
                            self.base_url,
                            current_pid + i,
                            api_key,
                            user_id,
                            rate_limiter,
                            **({"error_sink": error_sinks[i]} if supports_error_sink else {}),
                        )
                        for i in range(batch_size)
                    ]
                    results = await asyncio.gather(*tasks)

                    batch_rows = []
                    finished = False
                    for i, (tags, status) in enumerate(results):
                        if tags is not None and not tags:
                            finished = True
                            break
                        if tags is None:
                            if status in (401, 403):
                                raise RuntimeError(
                                    f"{self.name} rejected authentication (HTTP {status}). "
                                    f"Check {env_prefix}_API_KEY and {env_prefix}_USER_ID."
                                )
                            err_detail = f" [{error_sinks[i][-1]}]" if error_sinks[i] else ""
                            raise RuntimeError(
                                f"{self.name} scrape failed at PID {current_pid + i} (status={status}); "
                                f"SQLite cursor preserved at {current_pid}.{err_detail}"
                            )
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

            if not owned_store:
                store.rebuild_fts()

            min_thresh = int(settings.get("min_post_thresh", 0))
            df = store.load_tags_df(source=self.name, min_post_thresh=min_thresh)
            completed_ok = True
            if df.empty:
                return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])
            df = df[df["category"] != 6]
            return df[["name", "category", "post_count", "aliases"]].reset_index(drop=True)
        finally:
            if owned_store:
                store.close()
                if completed_ok and staging is not None:
                    for suffix in ("", "-wal", "-shm"):
                        staging.with_name(f"{staging.name}{suffix}").unlink(missing_ok=True)

    def fetch_tags(self, settings: dict, on_progress=None) -> pd.DataFrame:
        return asyncio.run(self.fetch_tags_async(settings, on_progress=on_progress))
