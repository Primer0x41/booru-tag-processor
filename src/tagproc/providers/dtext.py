"""Lightweight DText wiki parser for Danbooru and e621 tag_groups."""

import re

_HEADING_RE = re.compile(r"^\s*h[1-6](?:#[^\s.]+)?\.\s*(.+?)\s*$", re.IGNORECASE)
_WIKI_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
_SKIP_NAMESPACES = ("help:", "howto:", "user:", "forum:", "pool:", "tag_group:", "e621:", "danbooru:")


def _normalize_section(raw: str) -> str:
    cleaned = re.sub(r"\[\[([^\[\]|]+)(?:\|[^\[\]]+)?\]\]", r"\1", raw)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned.strip().lower()).strip("_")
    return cleaned


def _normalize_tag(raw: str) -> str:
    return raw.strip().lower().replace(" ", "_")


def parse_wiki_tag_group(body: str) -> list[tuple[str, str]]:
    """Extract (section, tag_name) pairs from a DText wiki page body."""
    if not body:
        return []

    section = ""
    results: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for line in str(body).splitlines():
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            section = _normalize_section(heading_match.group(1))
            continue

        for match in _WIKI_LINK_RE.finditer(line):
            target = match.group(1).split("|", 1)[0].strip()
            if not target or target.startswith("#"):
                continue
            tag_name = _normalize_tag(target).split("#", 1)[0].strip()
            if not tag_name or tag_name == "tag_groups":
                continue
            if any(tag_name.startswith(ns) for ns in _SKIP_NAMESPACES):
                continue
            pair = (section, tag_name)
            if pair not in seen:
                seen.add(pair)
                results.append(pair)

    return results


def extract_wiki_links(body: str) -> list[str]:
    """Extract raw wiki page titles linked via [[title]] in a DText index page."""
    if not body:
        return []
    titles: list[str] = []
    seen: set[str] = set()
    for match in _WIKI_LINK_RE.finditer(str(body)):
        target = match.group(1).split("|", 1)[0].strip()
        if not target or target.startswith("#"):
            continue
        low = target.lower()
        if any(low.startswith(ns) for ns in ("help:", "howto:", "user:", "forum:", "pool:")):
            continue
        norm = _normalize_tag(target)
        if norm and norm not in seen:
            seen.add(norm)
            titles.append(norm)
    return titles
