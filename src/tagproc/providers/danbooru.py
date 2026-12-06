"""Danbooru API tag and alias provider."""

import asyncio

import aiohttp
import pandas as pd

from tagproc import project_root
from tagproc.config import DBR_TAG_GROUPS_URL, DBR_TARGETS, default_output_dir
from tagproc.core.merge import add_aliases
from tagproc.core.store import SnapshotStore
from tagproc.log import get_logger
from tagproc.providers.base import ProviderCapabilities
from tagproc.providers.dtext import parse_wiki_tag_group

logger = get_logger(__name__)


class RateLimiter:
    """Limits requests to a fixed interval."""

    def __init__(self, interval: float = 1.0):
        self.interval = interval
        self.lock = asyncio.Lock()
        self.last_request = 0.0
        self.backoff_until = 0.0

    async def penalize(self, delay: float) -> None:
        """Push back the next allowed request across all callers."""
        async with self.lock:
            target = asyncio.get_running_loop().time() + max(0.0, delay)
            if target > self.backoff_until:
                self.backoff_until = target

    async def wait(self) -> None:
        """Wait until the next request is allowed."""
        async with self.lock:
            now = asyncio.get_running_loop().time()
            next_allowed = max(self.last_request + self.interval, self.backoff_until)
            if next_allowed > now:
                await asyncio.sleep(next_allowed - now)
            self.last_request = asyncio.get_running_loop().time()


def below_min_posts(item, settings) -> bool:
    thresh = int(settings["min_post_thresh"])
    for key in ("post_count", "consequent_post_count", "antecedent_post_count"):
        if key in item and item[key] is not None:
            return int(item[key]) < thresh
    return False


def retry_after_seconds(headers, default_delay: float) -> float:
    raw = headers.get("Retry-After") if headers else None
    if raw is not None:
        try:
            return max(float(raw), default_delay)
        except (TypeError, ValueError):
            pass
    return default_delay


async def scrape_page(session, base_url, page, rate_limiter, max_retries=5, backoff=3):
    """Scrape a single Danbooru API page with retries, 429 backoff, and rate limiting."""
    page_url = f"{base_url}&page={page}" if "?" in base_url else f"{base_url}?page={page}"
    last_status = None

    for attempt in range(1, max_retries + 1):
        retry_delay = min(60.0, backoff * (2 ** (attempt - 1)))
        try:
            if rate_limiter is not None:
                await rate_limiter.wait()

            async with session.get(page_url) as resp:
                if resp.status == 410:
                    logger.info("Page %s returned 410 Gone — skipping retries.", page)
                    return "GONE", 410
                if resp.status in (401, 403):
                    return None, resp.status
                if resp.status == 429:
                    last_status = 429
                    retry_delay = retry_after_seconds(getattr(resp, "headers", None), retry_delay)
                    logger.warning(
                        "[Attempt %d/%d] HTTP 429 rate-limited on page %s; sleeping %.1fs",
                        attempt,
                        max_retries,
                        page,
                        retry_delay,
                    )
                    if attempt < max_retries:
                        if rate_limiter is not None and hasattr(rate_limiter, "penalize"):
                            await rate_limiter.penalize(retry_delay)
                        else:
                            await asyncio.sleep(retry_delay)
                    continue
                resp.raise_for_status()
                data = await resp.json()
                if attempt > 1:
                    logger.info("Successfully retried page %s on attempt %d.", page, attempt)
                return data, resp.status
        except aiohttp.ClientResponseError as e:
            logger.warning("[Attempt %d/%d] Error scraping page %s: %s", attempt, max_retries, page, e)
            last_status = e.status
        except Exception as e:
            logger.warning("[Attempt %d/%d] Error scraping page %s: %s", attempt, max_retries, page, e)
            last_status = None

        if attempt < max_retries:
            await asyncio.sleep(retry_delay)

    logger.error("Giving up on page %s after %d attempts.", page, max_retries)
    return None, last_status


async def scrape_target(
    session,
    url,
    target_name,
    stop_check=None,
    settings=None,
    rate_limiter=None,
    on_progress=None,
    max_pages: int | None = None,
):
    """Scrape one Danbooru endpoint in batches of 5 pages concurrently."""
    page = 1
    batch_size = 5
    merged_data = []

    if on_progress is None:
        print(f"\nStarting scraping for target '{target_name}' ({url})")
    while max_pages is None or page <= max_pages:
        end_page = min(page + batch_size - 1, max_pages) if max_pages is not None else page + batch_size - 1
        page_nums = list(range(page, end_page + 1))
        tasks = [scrape_page(session, url, p, rate_limiter) for p in page_nums]
        raw_results = await asyncio.gather(*tasks)
        results = []
        pages_with_status = []

        for page_num, (result, status) in zip(page_nums, raw_results):
            if result is None:
                raise RuntimeError(
                    f"Target '{target_name}': Failed to scrape page {page_num} (status={status}). Aborting to avoid silent data loss."
                )
            results.append(result)
            pages_with_status.append(f"{page_num}({status})" if status and status != 200 else f"{page_num}")

        if on_progress is not None:
            on_progress(target_name, page_nums[-1], len(merged_data))
        else:
            print(f"Target '{target_name}': Processed pages [{', '.join(pages_with_status)}]")

        if all(
            result == "GONE"
            or (isinstance(result, list) and not result)
            or (isinstance(result, dict) and not result)
            for result in results
        ):
            if on_progress is None:
                print(f"Target '{target_name}': No more content found. Finishing scraping.")
            break

        for result in results:
            if result != "GONE":
                if isinstance(result, list):
                    merged_data.extend(result)
                else:
                    merged_data.append(result)

        if stop_check:
            for item in merged_data[-len(page_nums) :]:
                if stop_check(item, settings):
                    if on_progress is None:
                        print(
                            f"Target '{target_name}': Early stop."
                            f"'{item.get('name', 'N/A')}' post_count={item.get('post_count', 'N/A')} < threshold {settings.get('min_post_thresh', '?')}"
                        )
                    return merged_data

        page += batch_size

    return merged_data


async def scrape_keyset(
    session,
    base_url: str,
    target_name: str,
    rate_limiter=None,
    state_store=None,
    state_key: str | None = None,
    max_pages: int | None = None,
    min_post_thresh: int = 0,
    on_progress=None,
    persist_tags: bool = False,
) -> list:
    """Scrape a Danbooru endpoint using keyset pagination (`page=b{min_id}`) to avoid offset limits and drift."""
    clean_url = base_url.replace("&search[order]=count", "").replace("?search[order]=count&", "?").replace("?search[order]=count", "")
    if min_post_thresh > 0 and "search[post_count]" not in clean_url:
        sep = "&" if "?" in clean_url else "?"
        clean_url = f"{clean_url}{sep}search[post_count]=>={int(min_post_thresh)}"
    cursor_id = None
    if state_store is not None and state_key:
        saved = state_store.get_scrape_state(state_key)
        if saved and saved.get("cursor"):
            cursor_id = int(saved["cursor"])

    collected: list = []
    pages_fetched = 0

    while max_pages is None or pages_fetched < max_pages:
        page_param = f"b{cursor_id}" if cursor_id is not None else 1
        result, status = await scrape_page(session, clean_url, page_param, rate_limiter)
        if result is None:
            raise RuntimeError(
                f"Target '{target_name}': Keyset scrape failed at cursor={cursor_id} (status={status})."
            )
        if result == "GONE" or not result:
            if state_store is not None and state_key:
                state_store.clear_scrape_state(state_key)
            break

        batch = result if isinstance(result, list) else [result]
        collected.extend(batch)
        pages_fetched += 1
        if persist_tags and state_store is not None:
            batch_df = pd.DataFrame(batch)
            if not batch_df.empty and {"name", "category", "post_count"}.issubset(batch_df.columns):
                state_store.upsert_tags(
                    "danbooru",
                    batch_df[["name", "category", "post_count"]],
                    kind="keyset",
                    rebuild_fts=False,
                )
        if on_progress is not None:
            on_progress(target_name, pages_fetched, len(collected))

        ids = [int(item["id"]) for item in batch if isinstance(item, dict) and item.get("id") is not None]
        if not ids:
            break
        cursor_id = min(ids)
        if state_store is not None and state_key:
            state_store.set_scrape_state(state_key, str(cursor_id), {"pages_fetched": pages_fetched})

    return collected


async def fetch_tags_async(settings: dict, on_progress=None) -> pd.DataFrame:
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(headers=settings.get("dbr_headers"), timeout=timeout) as session:
        rate_limiter = RateLimiter(1.0)

        df1_target = DBR_TARGETS.get(1)
        min_thresh = int(settings.get("min_post_thresh", 0))
        if settings.get("dbr_keyset"):
            base_dir = default_output_dir(settings.get("output_dir"), root=project_root())
            staging = base_dir / "snapshots" / "staging_danbooru_keyset.sqlite"
            staging_store = SnapshotStore(staging)
            completed_ok = False
            try:
                await scrape_keyset(
                    session,
                    df1_target["url"],
                    df1_target["name"],
                    rate_limiter=rate_limiter,
                    state_store=staging_store,
                    state_key="danbooru:keyset",
                    min_post_thresh=min_thresh,
                    on_progress=on_progress,
                    persist_tags=True,
                )
                staged_df = staging_store.load_tags_df(source="danbooru", min_post_thresh=min_thresh)
                completed_ok = True
                if staged_df.empty:
                    return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])
                df1 = staged_df[["name", "category", "post_count"]].drop_duplicates(subset=["name"], keep="first")
            finally:
                staging_store.close()
                if completed_ok:
                    for suffix in ("", "-wal", "-shm"):
                        staging.with_name(f"{staging.name}{suffix}").unlink(missing_ok=True)
        else:
            df1_json = await scrape_target(
                session,
                df1_target["url"],
                df1_target["name"],
                stop_check=below_min_posts,
                settings=settings,
                rate_limiter=rate_limiter,
                on_progress=on_progress,
            )
            if not df1_json:
                return pd.DataFrame(columns=["name", "category", "post_count", "aliases"])

            df1 = pd.DataFrame(df1_json)
            df1 = df1[df1["post_count"] >= min_thresh]
            df1 = df1[["name", "category", "post_count"]]
            df1 = df1.sort_values(by="post_count", ascending=False).drop_duplicates(subset=["name"], keep="first")

        if df1.empty:
            df1["aliases"] = ""
            return df1

        if settings.get("incl_aliases") == "y":
            df2_target = DBR_TARGETS.get(2)
            df2_json = await scrape_target(
                session,
                df2_target["url"],
                df2_target["name"],
                stop_check=below_min_posts,
                settings=settings,
                rate_limiter=rate_limiter,
                on_progress=on_progress,
                max_pages=int(settings.get("dbr_alias_max_pages", 100)),
            )
            if not df2_json:
                df1["aliases"] = ""
                return df1

            df2 = pd.DataFrame(df2_json)
            if settings.get("dbr_incl_deleted_alias") == "n":
                df2 = df2[df2["status"] == "active"]
            df2 = df2[["antecedent_name", "consequent_name"]]
            return add_aliases(df1, df2)

        df1["aliases"] = ""
        return df1


def fetch_tags(settings: dict, on_progress=None) -> pd.DataFrame:
    """Process Danbooru tags and aliases asynchronously."""
    return asyncio.run(fetch_tags_async(settings, on_progress=on_progress))


async def fetch_implications_async(settings: dict, on_progress=None) -> pd.DataFrame:
    """Fetch Danbooru tag_implications for building character/series graphs."""
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(headers=settings.get("dbr_headers"), timeout=timeout) as session:
        rate_limiter = RateLimiter(1.0)
        target = DBR_TARGETS.get(3)
        raw_json = await scrape_target(
            session,
            target["url"],
            target["name"],
            stop_check=below_min_posts,
            settings=settings,
            rate_limiter=rate_limiter,
            on_progress=on_progress,
            max_pages=int(settings.get("dbr_implication_max_pages", 100)),
        )
        if not raw_json:
            return pd.DataFrame(columns=["antecedent_name", "consequent_name", "status"])
        df = pd.DataFrame(raw_json)
        if "status" in df.columns:
            df = df[df["status"] == "active"]
        else:
            df["status"] = "active"
        return df[["antecedent_name", "consequent_name", "status"]].drop_duplicates()


def fetch_implications(settings: dict, on_progress=None) -> pd.DataFrame:
    """Fetch Danbooru tag implications synchronously."""
    return asyncio.run(fetch_implications_async(settings, on_progress=on_progress))


async def fetch_tag_groups_async(settings: dict, on_progress=None) -> pd.DataFrame:
    """Fetch Danbooru `tag_group:*` wiki pages and parse DText tag lists."""
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(headers=settings.get("dbr_headers"), timeout=timeout) as session:
        rate_limiter = RateLimiter(1.0)
        raw_json = await scrape_target(
            session,
            DBR_TAG_GROUPS_URL,
            "Tag Groups",
            settings=settings,
            rate_limiter=rate_limiter,
            on_progress=on_progress,
            max_pages=int(settings.get("dbr_tag_group_max_pages", 20)),
        )
        if not raw_json:
            return pd.DataFrame(columns=["group_name", "section", "tag_name"])

        rows: list[dict[str, str]] = []
        for page in raw_json:
            if page.get("is_deleted"):
                continue
            title = str(page.get("title", "")).strip().lower()
            if not title.startswith("tag_group:"):
                continue
            group_name = title[len("tag_group:") :].strip().replace(" ", "_")
            if not group_name:
                continue
            for section, tag_name in parse_wiki_tag_group(page.get("body", "")):
                rows.append({"group_name": group_name, "section": section, "tag_name": tag_name})

        if not rows:
            return pd.DataFrame(columns=["group_name", "section", "tag_name"])
        return pd.DataFrame(rows).drop_duplicates()


def fetch_tag_groups(settings: dict, on_progress=None) -> pd.DataFrame:
    """Fetch Danbooru `tag_group:*` wiki pages synchronously."""
    return asyncio.run(fetch_tag_groups_async(settings, on_progress=on_progress))


class DanbooruProvider:
    name = "danbooru"
    capabilities = ProviderCapabilities(
        supports_implications=True,
        supports_tag_groups=True,
    )

    def fetch_tags(self, settings: dict, on_progress=None) -> pd.DataFrame:
        return fetch_tags(settings, on_progress=on_progress)
