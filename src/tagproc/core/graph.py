"""Alias closure, cycle resolution, and tag implication graph engine."""

from collections import defaultdict, deque

import pandas as pd

from tagproc.core.store import SnapshotStore


class TagGraph:
    """In-memory directed graph over canonical tags, aliases, and tag implications."""

    def __init__(
        self,
        tags_df: pd.DataFrame,
        aliases_df: pd.DataFrame | None = None,
        implications_df: pd.DataFrame | None = None,
    ):
        self.tags_df = tags_df.copy() if tags_df is not None else pd.DataFrame()
        self.aliases_df = aliases_df.copy() if aliases_df is not None else pd.DataFrame()
        self.implications_df = implications_df.copy() if implications_df is not None else pd.DataFrame()

        self.tag_meta: dict[str, dict] = {}
        self.canonical_tags: set[str] = set()
        self._load_tags()

        self.alias_edges: dict[str, str] = {}
        self.alias_cycles: list[list[str]] = []
        self._resolved_cache: dict[str, str] = {}
        self._load_aliases()

        self.parents: dict[str, set[str]] = defaultdict(set)
        self.children: dict[str, set[str]] = defaultdict(set)
        self._load_implications()

    @classmethod
    def from_store(cls, store: SnapshotStore, source: str | None = None) -> "TagGraph":
        """Construct a TagGraph from a SQLite SnapshotStore."""
        tags_df = store.load_tags_df(source=source, min_post_thresh=0)
        if source:
            src = source.strip().lower()
            aliases_df = pd.read_sql_query(
                "SELECT antecedent, consequent, status FROM aliases WHERE source = ?",
                store.conn,
                params=[src],
            )
            imp_df = pd.read_sql_query(
                "SELECT antecedent, consequent, status FROM implications WHERE source = ?",
                store.conn,
                params=[src],
            )
        else:
            aliases_df = pd.read_sql_query("SELECT antecedent, consequent, status FROM aliases", store.conn)
            imp_df = pd.read_sql_query("SELECT antecedent, consequent, status FROM implications", store.conn)
        return cls(tags_df, aliases_df=aliases_df, implications_df=imp_df)

    def _load_tags(self) -> None:
        if self.tags_df.empty:
            return
        for row in self.tags_df.to_dict("records"):
            name = str(row["name"]).strip()
            if not name:
                continue
            self.canonical_tags.add(name)
            prev = self.tag_meta.get(name)
            post_count = int(row.get("post_count", 0))
            if prev is None or post_count > prev["post_count"]:
                self.tag_meta[name] = {
                    "name": name,
                    "canonical_category": str(row.get("canonical_category", "general")),
                    "post_count": post_count,
                    "aliases": str(row.get("aliases", row.get("aliases_text", ""))),
                }

    def _load_aliases(self) -> None:
        if not self.aliases_df.empty:
            ant_col = "antecedent" if "antecedent" in self.aliases_df.columns else "antecedent_name"
            con_col = "consequent" if "consequent" in self.aliases_df.columns else "consequent_name"
            for ant, con in zip(self.aliases_df[ant_col], self.aliases_df[con_col]):
                a = str(ant).strip()
                c = str(con).strip()
                if a and c and a != c:
                    self.alias_edges[a] = c

        # Also incorporate comma-separated aliases stored on tag rows when no explicit edge exists
        for name, meta in self.tag_meta.items():
            for raw_alias in meta.get("aliases", "").split(","):
                a = raw_alias.strip()
                if a and a != name and a not in self.alias_edges:
                    self.alias_edges[a] = name

    def _load_implications(self) -> None:
        if self.implications_df.empty:
            return
        ant_col = "antecedent" if "antecedent" in self.implications_df.columns else "antecedent_name"
        con_col = "consequent" if "consequent" in self.implications_df.columns else "consequent_name"
        for ant, con in zip(self.implications_df[ant_col], self.implications_df[con_col]):
            a = str(ant).strip()
            c = str(con).strip()
            if a and c and a != c:
                self.parents[a].add(c)
                self.children[c].add(a)

    def resolve_alias(self, tag: str) -> str:
        """Resolve multi-hop aliases transitively, breaking cycles deterministically."""
        if tag in self._resolved_cache:
            return self._resolved_cache[tag]

        path: list[str] = []
        seen: dict[str, int] = {}
        cur = tag
        while cur in self.alias_edges:
            if cur in seen:
                cycle = path[seen[cur] :]
                if cycle and cycle not in self.alias_cycles:
                    self.alias_cycles.append(cycle)
                canonical = min(cycle) if cycle else cur
                for node in path:
                    self._resolved_cache[node] = canonical
                return canonical
            seen[cur] = len(path)
            path.append(cur)
            cur = self.alias_edges[cur]

        for node in path:
            self._resolved_cache[node] = cur
        return cur

    def aliases_by_tag(self) -> dict[str, list[str]]:
        """Return deduplicated aliases per canonical tag, excluding active canonical tag collisions."""
        grouped: dict[str, set[str]] = defaultdict(set)
        for ant in self.alias_edges:
            if ant in self.canonical_tags:
                continue
            target = self.resolve_alias(ant)
            if target != ant:
                grouped[target].add(ant)
        return {tag: sorted(aliases) for tag, aliases in grouped.items()}

    def ancestors(self, tag: str) -> list[str]:
        """Return all ancestor implications (BFS order, cycle-safe)."""
        visited: set[str] = {tag}
        queue = deque(sorted(self.parents.get(tag, ())))
        ancestors: list[str] = []
        while queue:
            cur = queue.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            ancestors.append(cur)
            for parent in sorted(self.parents.get(cur, ())):
                if parent not in visited:
                    queue.append(parent)
        return ancestors

    def inspect_tag(self, tag: str) -> dict:
        """Return canonical target, aliases, direct parents/children, and transitive parents."""
        canonical = self.resolve_alias(tag)
        aliases_map = self.aliases_by_tag()
        meta = self.tag_meta.get(canonical, {})
        return {
            "query": tag,
            "canonical": canonical,
            "canonical_category": meta.get("canonical_category", "unknown"),
            "post_count": meta.get("post_count", 0),
            "aliases": aliases_map.get(canonical, []),
            "direct_parents": sorted(self.parents.get(canonical, ())),
            "transitive_parents": self.ancestors(canonical),
            "direct_children": sorted(self.children.get(canonical, ())),
        }

    def characters_by_series(self, min_post_thresh: int = 0) -> dict[str, list[str]]:
        """Group character tags under copyright/series parents via implications."""
        series_groups: dict[str, list[tuple[int, str]]] = defaultdict(list)

        for name, meta in self.tag_meta.items():
            if meta["canonical_category"] != "character" or meta["post_count"] < min_post_thresh:
                continue
            ancestors = self.ancestors(name)
            copyrights = [
                a for a in ancestors if self.tag_meta.get(a, {}).get("canonical_category") == "copyright"
            ]
            if copyrights:
                # Pick highest-post-count copyright series if multiple exist
                best_series = max(
                    copyrights,
                    key=lambda c: self.tag_meta.get(c, {}).get("post_count", 0),
                )
                series_groups[best_series].append((meta["post_count"], name))
            else:
                series_groups["unassigned"].append((meta["post_count"], name))

        return {
            series: [name for _, name in sorted(items, key=lambda x: (-x[0], x[1]))]
            for series, items in sorted(series_groups.items(), key=lambda x: x[0])
        }

    def species_tree(self, min_post_thresh: int = 0) -> dict[str, list[str]]:
        """Group species tags under their direct parent species tag (or 'root')."""
        groups: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for name, meta in self.tag_meta.items():
            if meta["canonical_category"] != "species" or meta["post_count"] < min_post_thresh:
                continue
            parent_species = [
                p for p in sorted(self.parents.get(name, ()))
                if self.tag_meta.get(p, {}).get("canonical_category") == "species"
            ]
            parent_key = parent_species[0] if parent_species else "root"
            groups[parent_key].append((meta["post_count"], name))

        return {
            parent: [name for _, name in sorted(items, key=lambda x: (-x[0], x[1]))]
            for parent, items in sorted(groups.items(), key=lambda x: x[0])
        }
