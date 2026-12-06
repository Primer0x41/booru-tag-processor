"""Moebooru API provider (Yande.re and Konachan)."""

import asyncio

import aiohttp
import pandas as pd

from tagproc.core.merge import add_aliases
from tagproc.providers.base import ProviderCapabilities
from tagproc.providers.danbooru import RateLimiter

MOEBOORU_URLS = {
    "yandere": "https://yande.re",
    "konachan": "https://konachan.com",
}

MOEBOORU_TAG_LIMITS = {
    "yandere": 1000,
    "konachan": 500,
}

MOEBOORU_HEADERS = {"User-Agent": "BooruTagProcessor"}


class MoebooruProvider:
    """Adapter for Moebooru-based sites (Yande.re, Konachan)."""

    def __init__(self, site_name: str, base_url: str | None = None):
        key = site_name.strip().lower()
        self.name = key
        self.base_url = (base_url or MOEBOORU_URLS.get(key, "")).rstrip("/")
        if not self.base_url:
            raise ValueError(f"Unknown Moebooru site '{site_name}'. Expected yandere or konachan.")
        self.tag_limit = MOEBOORU_TAG_LIMITS.get(key, 500)
        self.capabilities = ProviderCapabilities()

    async def _fetch_json(self, session, url: str, rate_limiter: RateLimiter, max_retries: int = 3) -> list[dict]:
        for attempt in range(1, max_retries + 1):
            try:
                await rate_limiter.wait()
                async with session.get(url) as resp:
                    if resp.status == 429:
                        delay = 5 * attempt
                        await rate_limiter.penalize(delay)
                        if attempt < max_retries:
                            await asyncio.sleep(delay)
                            continue
                        raise RuntimeError(f"HTTP 429 rate-limited after {max_retries} attempts for {url}")
                    resp.raise_for_status()
                    data = await resp.json()
                    return data if isinstance(data, list) else []
            except aiohttp.ClientResponseError as exc:
                if exc.status in (401, 403) or attempt >= max_retries:
                    raise
            except Exception:
                if attempt >= max_retries:
                    raise
            await asyncio.sleep(2 * attempt)
        return []

    async def fetch_tags_async(
        self,
        settings: dict,
        max_pages: int | None = None,
        on_progress=None,
    ) -> pd.DataFrame:
        min_thresh = int(settings.get("min_post_thresh", 0))
        rate_limiter = RateLimiter(0.5)
        timeout = aiohttp.ClientTimeout(total=30)

        tag_rows: list[dict] = []
        async with aiohttp.ClientSession(timeout=timeout, headers=MOEBOORU_HEADERS) as session:
            page = 1
            while max_pages is None or page <= max_pages:
                url = f"{self.base_url}/tag.json?order=count&limit={self.tag_limit}&page={page}"
                batch = await self._fetch_json(session, url, rate_limiter)
                if not batch:
                    break
                tag_rows.extend(batch)
                if on_progress is not None:
                    on_progress(self.name, page, len(tag_rows))
                counts = [int(item.get("count", 0)) for item in batch]
                if counts and min(counts) < min_thresh:
                    break
                page += 1

            if not tag_rows:
                return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])

            df = pd.DataFrame(tag_rows)
            df = df.rename(columns={"count": "post_count", "type": "category"})
            df["post_count"] = pd.to_numeric(df["post_count"], errors="coerce").fillna(0).astype(int)
            df["category"] = pd.to_numeric(df["category"], errors="coerce").fillna(0).astype(int)
            df = df[df["post_count"] >= min_thresh]
            df = df[["name", "category", "post_count"]].sort_values(by="post_count", ascending=False).drop_duplicates(
                subset=["name"], keep="first"
            )
            if df.empty:
                df["aliases"] = ""
                return df

            if settings.get("incl_aliases") == "y":
                alias_rate_limiter = RateLimiter(0.25)
                alias_rows: list[dict] = []
                alias_page = 1
                batch_size = 5
                while max_pages is None or alias_page <= max_pages:
                    pages = [
                        alias_page + i
                        for i in range(batch_size)
                        if max_pages is None or alias_page + i <= max_pages
                    ]
                    batches = await asyncio.gather(
                        *(
                            self._fetch_json(
                                session,
                                f"{self.base_url}/tag_alias.json?page={p}",
                                alias_rate_limiter,
                            )
                            for p in pages
                        )
                    )
                    done = False
                    for p, alias_batch in zip(pages, batches):
                        if not alias_batch:
                            done = True
                            break
                        alias_rows.extend(alias_batch)
                        if on_progress is not None:
                            on_progress(f"{self.name}_aliases", p, len(alias_rows))
                    if done:
                        break
                    alias_page += len(pages)
                if alias_rows and "name" in alias_rows[0] and "alias_id" in alias_rows[0]:
                    id_to_name = {
                        int(r["id"]): r["name"]
                        for r in tag_rows
                        if r.get("id") is not None and r.get("name")
                    }
                    pairs = [
                        {"antecedent_name": a["name"], "consequent_name": id_to_name[int(a["alias_id"])]}
                        for a in alias_rows
                        if a.get("alias_id") not in (None, "") and int(a["alias_id"]) in id_to_name
                    ]
                    if pairs:
                        return add_aliases(df, pd.DataFrame(pairs))

            df["aliases"] = ""
            return df

    def fetch_tags(self, settings: dict, on_progress=None) -> pd.DataFrame:
        return asyncio.run(self.fetch_tags_async(settings, on_progress=on_progress))
