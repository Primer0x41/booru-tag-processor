"""Hierarchical YAML and TXT wildcard compiler powered by TagGraph."""

from pathlib import Path

import yaml

from tagproc.core.graph import TagGraph
from tagproc.core.store import SnapshotStore


def _write_txt(path: Path, items: list[str]) -> str:
    content = "\n".join(items) + ("\n" if items else "")
    path.write_text(content, encoding="utf-8")
    return str(path)


def _write_yaml(path: Path, payload: dict | list) -> str:
    text = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
    path.write_text(text, encoding="utf-8")
    return str(path)


def export_wildcards(
    store: SnapshotStore,
    output_dir: str | Path,
    min_post_thresh: int = 25,
    top_n: int | None = None,
    fmt: str = "both",
) -> dict:
    """Compile artist, copyright, character-by-series, and species wildcard packs."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt_norm = fmt.strip().lower()
    if fmt_norm not in ("yaml", "txt", "both"):
        raise ValueError(f"Unsupported wildcard format '{fmt}'. Expected yaml, txt, or both.")

    graph = TagGraph.from_store(store)
    written: list[str] = []

    def _top_tags(category: str) -> list[str]:
        rows = [
            (meta["post_count"], name)
            for name, meta in graph.tag_meta.items()
            if meta["canonical_category"] == category and meta["post_count"] >= min_post_thresh
        ]
        rows.sort(key=lambda x: (-x[0], x[1]))
        names = [name for _, name in rows]
        return names[:top_n] if top_n else names

    artists = _top_tags("artist")
    copyrights = _top_tags("copyright")
    characters_flat = _top_tags("character")
    species_flat = _top_tags("species")

    series_groups = graph.characters_by_series(min_post_thresh=min_post_thresh)
    species_tree = graph.species_tree(min_post_thresh=min_post_thresh)
    if top_n:
        series_groups = {k: v[:top_n] for k, v in series_groups.items()}
        species_tree = {k: v[:top_n] for k, v in species_tree.items()}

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
