"""Hierarchical YAML and TXT wildcard compiler powered by TagGraph."""

from collections import defaultdict
from fnmatch import fnmatch
from pathlib import Path
import re

import yaml

from tagproc.core.graph import TagGraph
from tagproc.core.store import SnapshotStore


def _write_txt(path: Path, items: list[str]) -> str:
    content = "\n".join(items) + ("\n" if items else "")
    path.write_text(content, encoding="utf-8")
    return str(path)


def _write_sectioned_txt(path: Path, sections: dict[str, list[str]]) -> str:
    blocks = [f"# {sec}\n" + "\n".join(tags) for sec, tags in sections.items() if tags]
    content = "\n\n".join(blocks) + ("\n" if blocks else "")
    path.write_text(content, encoding="utf-8")
    return str(path)


def _write_yaml(path: Path, payload: dict | list) -> str:
    text = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
    path.write_text(text, encoding="utf-8")
    return str(path)


def _safe_filename(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip().lower()).strip("_")
    return cleaned or "wildcards"


def _sort_and_cap(graph: TagGraph, tags: set[str], min_post_thresh: int, top_n: int | None) -> list[str]:
    rows: list[tuple[int, str]] = []
    for raw in tags:
        name = graph.resolve_alias(raw)
        meta = graph.tag_meta.get(name)
        if not meta or meta["post_count"] < min_post_thresh:
            continue
        rows.append((meta["post_count"], name))
    rows.sort(key=lambda x: (-x[0], x[1]))
    deduped = list(dict.fromkeys(name for _, name in rows))
    return deduped[: max(0, int(top_n))] if top_n is not None else deduped


def _apply_excludes(tags: list[str], excludes: list[str] | None) -> list[str]:
    if not excludes:
        return tags
    return [t for t in tags if not any(fnmatch(t, pat.strip().lower()) for pat in excludes if pat.strip())]


def _resolve_group_payload(
    store: SnapshotStore,
    graph: TagGraph,
    group_name: str,
    min_post_thresh: int,
    top_n: int | None,
    source: str | None,
) -> tuple[list[str], dict[str, list[str]] | list[str]]:
    df = store.load_tag_groups_df(source=source, group_name=group_name)
    if df.empty:
        return [], []

    by_section: dict[str, set[str]] = defaultdict(set)
    all_tags: set[str] = set()
    for _, row in df.iterrows():
        sec = str(row["section"]).strip()
        tag = str(row["tag_name"]).strip()
        if tag:
            by_section[sec].add(tag)
            all_tags.add(tag)

    flat = _sort_and_cap(graph, all_tags, min_post_thresh, top_n)
    has_sections = any(k != "" for k in by_section)
    if not has_sections:
        return flat, flat

    nested: dict[str, list[str]] = {}
    for sec, sec_tags in sorted(by_section.items()):
        key = sec or "general"
        items = _sort_and_cap(graph, sec_tags, min_post_thresh, top_n)
        if items:
            nested[key] = items
    return flat, nested


def _parse_filter_expr(expr: str) -> tuple[str, list[str]]:
    if ":" not in expr:
        raise ValueError(f"Invalid filter '{expr}'. Expected <kind>:<value> (e.g. series:touhou, pattern:*_hair).")
    kind, raw_val = expr.split(":", 1)
    kind_norm = kind.strip().lower()
    values = [v.strip() for v in raw_val.split(",") if v.strip()]
    if not values:
        raise ValueError(f"Filter '{expr}' is missing a value after ':'.")
    return kind_norm, values


def _unique_stem(base_stem: str, kind: str, used_stems: set[str]) -> str:
    if base_stem not in used_stems:
        used_stems.add(base_stem)
        return base_stem
    prefixed = _safe_filename(f"{kind}_{base_stem}")
    if not base_stem.startswith(f"{kind}_") and prefixed not in used_stems:
        used_stems.add(prefixed)
        return prefixed
    idx = 2
    while f"{base_stem}_{idx}" in used_stems:
        idx += 1
    unique = f"{base_stem}_{idx}"
    used_stems.add(unique)
    return unique


def _export_rule(
    name: str,
    rule: dict,
    store: SnapshotStore,
    graph: TagGraph,
    out_dir: Path,
    fmt_norm: str,
    default_min_posts: int,
    default_top_n: int | None,
    source: str | None,
    stem_override: str | None = None,
) -> tuple[list[str], int]:
    min_posts = int(rule.get("min_posts", default_min_posts))
    raw_top_n = rule.get("top_n", default_top_n)
    top_n = max(0, int(raw_top_n)) if raw_top_n is not None else None
    raw_cats = rule.get("categories") or ([rule["category"]] if rule.get("category") else [])
    cat_set = {str(c).strip().lower() for c in raw_cats if str(c).strip()}
    cat_single = next(iter(cat_set)) if len(cat_set) == 1 else None
    excludes = rule.get("exclude") or []

    collected: set[str] = set()
    series_map: dict[str, list[str]] | None = None
    nested_group: dict[str, list[str]] | list[str] | None = None
    selectors_used: list[str] = []

    if rule.get("series"):
        selectors_used.append("series")
        series_list = [str(s) for s in rule["series"]]
        series_map = graph.characters_by_series(min_post_thresh=min_posts, series=series_list)
        if excludes:
            series_map = {k: filtered for k, v in series_map.items() if (filtered := _apply_excludes(v, excludes))}
        for items in series_map.values():
            collected.update(items)

    if rule.get("species"):
        selectors_used.append("species")
        for clade in rule["species"]:
            collected.update(graph.tags_by_root(str(clade), min_post_thresh=min_posts, category="species"))

    if rule.get("roots"):
        selectors_used.append("roots")
        for root in rule["roots"]:
            root_tags = graph.tags_by_root(str(root), min_post_thresh=min_posts, category=cat_single)
            if len(cat_set) > 1:
                root_tags = [t for t in root_tags if graph.tag_meta.get(t, {}).get("canonical_category") in cat_set]
            collected.update(root_tags)

    if rule.get("patterns"):
        selectors_used.append("patterns")
        patterns = [str(p).strip().lower() for p in rule["patterns"] if str(p).strip()]
        for tag_name, meta in graph.tag_meta.items():
            if meta["post_count"] < min_posts:
                continue
            if cat_set and meta["canonical_category"] not in cat_set:
                continue
            if any(fnmatch(tag_name.lower(), pat) for pat in patterns):
                collected.add(tag_name)

    if cat_set and not any(rule.get(k) for k in ("series", "species", "roots", "patterns", "tag_groups", "groups")):
        selectors_used.append("categories")
        for tag_name, meta in graph.tag_meta.items():
            if meta["canonical_category"] in cat_set and meta["post_count"] >= min_posts:
                collected.add(tag_name)

    group_names = rule.get("tag_groups") or rule.get("groups") or []
    if group_names:
        selectors_used.append("tag_groups")
        if len(group_names) == 1 and not collected:
            flat, nested = _resolve_group_payload(store, graph, str(group_names[0]), min_posts, None, source)
            flat = _apply_excludes(flat, excludes)
            if isinstance(nested, dict):
                nested_group = {k: filtered for k, v in nested.items() if (filtered := _apply_excludes(v, excludes))}
            else:
                nested_group = flat
            collected.update(flat)
        else:
            for gname in group_names:
                flat, _ = _resolve_group_payload(store, graph, str(gname), min_posts, None, source)
                collected.update(flat)

    final_flat = _apply_excludes(_sort_and_cap(graph, collected, min_posts, None), excludes)
    if top_n is not None:
        final_flat = final_flat[:top_n]
    allowed = set(final_flat)

    if len(selectors_used) > 1:
        yaml_payload: dict | list = {name: final_flat}
    elif series_map is not None:
        if top_n is not None:
            series_map = {k: filtered for k, v in series_map.items() if (filtered := [t for t in v if t in allowed])}
        yaml_payload = {"characters": series_map}
    elif isinstance(nested_group, dict):
        if top_n is not None:
            nested_group = {k: filtered for k, v in nested_group.items() if (filtered := [t for t in v if t in allowed])}
        yaml_payload = {name: nested_group}
    else:
        yaml_payload = {name: final_flat}

    written: list[str] = []
    stem = stem_override or _safe_filename(name)
    if fmt_norm in ("txt", "both"):
        if len(selectors_used) == 1 and isinstance(nested_group, dict):
            written.append(_write_sectioned_txt(out_dir / f"{stem}.txt", nested_group))
        else:
            written.append(_write_txt(out_dir / f"{stem}.txt", final_flat))
    if fmt_norm in ("yaml", "both"):
        written.append(_write_yaml(out_dir / f"{stem}.yaml", yaml_payload))
    return written, len(final_flat)


def export_wildcards(
    store: SnapshotStore,
    output_dir: str | Path,
    min_post_thresh: int = 25,
    top_n: int | None = None,
    fmt: str = "both",
    filters: list[str] | None = None,
    spec_path: str | Path | None = None,
    only: list[str] | None = None,
    source: str | None = None,
) -> dict:
    """Compile artist, copyright, character-by-series, species, or filtered wildcard packs."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt_norm = fmt.strip().lower()
    if fmt_norm not in ("yaml", "txt", "both"):
        raise ValueError(f"Unsupported wildcard format '{fmt}'. Expected yaml, txt, or both.")

    graph = TagGraph.from_store(store, source=source)
    written: list[str] = []
    counts: dict[str, int] = {}

    if filters or spec_path:
        used_stems: set[str] = set()
        if spec_path:
            raw_spec = yaml.safe_load(Path(spec_path).read_text(encoding="utf-8")) or {}
            if not isinstance(raw_spec, dict):
                raise ValueError(f"Wildcard spec '{spec_path}' must be a YAML mapping of rule_name -> rule.")
            only_set = {o.strip() for o in only if o.strip()} if only else None
            for rule_name, rule_body in raw_spec.items():
                if only_set is not None and str(rule_name) not in only_set:
                    continue
                stem = _unique_stem(_safe_filename(str(rule_name)), "spec", used_stems)
                files, cnt = _export_rule(
                    str(rule_name),
                    dict(rule_body or {}),
                    store,
                    graph,
                    out_dir,
                    fmt_norm,
                    min_post_thresh,
                    top_n,
                    source,
                    stem_override=stem,
                )
                written.extend(files)
                counts[str(rule_name)] = cnt

        if filters:
            for expr in filters:
                kind, values = _parse_filter_expr(expr)
                if kind == "series":
                    rule_name = "characters_" + "_".join(values)
                    rule = {"series": values}
                elif kind == "species":
                    rule_name = "species_" + "_".join(values)
                    rule = {"species": values}
                elif kind == "group":
                    rule_name = "_".join(values)
                    rule = {"tag_groups": values}
                elif kind == "root":
                    rule_name = "_".join(values)
                    rule = {"roots": values}
                elif kind == "pattern":
                    rule_name = "pattern_" + "_".join(_safe_filename(v) for v in values)
                    rule = {"patterns": values}
                elif kind == "category":
                    rule_name = "_".join(values)
                    rule = {"categories": values}
                else:
                    raise ValueError(
                        f"Unsupported filter kind '{kind}'. Expected series, species, group, root, pattern, or category."
                    )
                stem = _unique_stem(_safe_filename(rule_name), kind, used_stems)
                files, cnt = _export_rule(
                    stem if stem != _safe_filename(rule_name) else rule_name,
                    rule,
                    store,
                    graph,
                    out_dir,
                    fmt_norm,
                    min_post_thresh,
                    top_n,
                    source,
                    stem_override=stem,
                )
                written.extend(files)
                counts[stem if stem != _safe_filename(rule_name) else rule_name] = cnt

        return {"output_dir": str(out_dir), "files_written": written, "counts": counts}

    def _top_tags(category: str) -> list[str]:
        rows = [
            (meta["post_count"], name)
            for name, meta in graph.tag_meta.items()
            if meta["canonical_category"] == category and meta["post_count"] >= min_post_thresh
        ]
        rows.sort(key=lambda x: (-x[0], x[1]))
        names = [name for _, name in rows]
        return names[: max(0, int(top_n))] if top_n is not None else names

    artists = _top_tags("artist")
    copyrights = _top_tags("copyright")
    characters_flat = _top_tags("character")
    species_flat = _top_tags("species")

    series_groups = graph.characters_by_series(min_post_thresh=min_post_thresh)
    species_tree = graph.species_tree(min_post_thresh=min_post_thresh)
    if top_n is not None:
        cap = max(0, int(top_n))
        series_groups = {k: v[:cap] for k, v in series_groups.items()}
        species_tree = {k: v[:cap] for k, v in species_tree.items()}

    if fmt_norm in ("txt", "both"):
        written.append(_write_txt(out_dir / "artists.txt", artists))
        written.append(_write_txt(out_dir / "copyrights.txt", copyrights))
        written.append(_write_txt(out_dir / "characters.txt", characters_flat))
        written.append(_write_txt(out_dir / "species.txt", species_flat))

    if fmt_norm in ("yaml", "both"):
        written.append(_write_yaml(out_dir / "artists.yaml", {"artists": artists}))
        written.append(_write_yaml(out_dir / "copyrights.yaml", {"copyrights": copyrights}))
        written.append(_write_yaml(out_dir / "characters_by_series.yaml", {"characters": series_groups}))
        written.append(_write_yaml(out_dir / "species_tree.yaml", {"species": species_tree}))

    return {
        "output_dir": str(out_dir),
        "files_written": written,
        "counts": {
            "artists": len(artists),
            "copyrights": len(copyrights),
            "characters": len(characters_flat),
            "series_groups": len(series_groups),
            "species": len(species_flat),
        },
    }
