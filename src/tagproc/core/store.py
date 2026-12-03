"""SQLite + FTS5 + Parquet Canonical Tag Snapshot Store."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

import pandas as pd

from tagproc.core.ir import normalize_tags

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS sources (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    source TEXT NOT NULL,
    name TEXT NOT NULL,
    canonical_category TEXT NOT NULL,
    raw_category INTEGER NOT NULL,
    post_count INTEGER NOT NULL DEFAULT 0,
    aliases_text TEXT NOT NULL DEFAULT '',
    deprecated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, name)
);

CREATE INDEX IF NOT EXISTS idx_tags_post_count ON tags (post_count DESC);
CREATE INDEX IF NOT EXISTS idx_tags_category ON tags (canonical_category);

CREATE TABLE IF NOT EXISTS aliases (
    source TEXT NOT NULL,
    antecedent TEXT NOT NULL,
    consequent TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    PRIMARY KEY (source, antecedent, consequent)
);

CREATE INDEX IF NOT EXISTS idx_aliases_consequent ON aliases (source, consequent);

CREATE TABLE IF NOT EXISTS implications (
    source TEXT NOT NULL,
    antecedent TEXT NOT NULL,
    consequent TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    PRIMARY KEY (source, antecedent, consequent)
);

CREATE INDEX IF NOT EXISTS idx_implications_antecedent ON implications (source, antecedent);
CREATE INDEX IF NOT EXISTS idx_implications_consequent ON implications (source, consequent);

CREATE TABLE IF NOT EXISTS scrape_state (
    provider TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS tags_fts USING fts5(
    name,
    aliases_text,
    source UNINDEXED,
    canonical_category UNINDEXED
);
"""


def _fts5_query_expr(query: str) -> str:
    """Escape a user query into safe FTS5 quoted prefix terms."""
    tokens = [tok for tok in query.strip().split() if tok]
    if not tokens:
        return ""
    parts = []
    for tok in tokens:
        escaped = tok.replace('"', '""')
        parts.append(f'"{escaped}"*')
    return " AND ".join(parts)


class SnapshotStore:
    """Transactional SQLite + FTS5 + Parquet snapshot store for booru tags."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA_SQL)

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def rebuild_fts(self) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM tags_fts;")
            self.conn.execute(
                "INSERT INTO tags_fts (name, aliases_text, source, canonical_category) "
                "SELECT name, aliases_text, source, canonical_category FROM tags;"
            )

    def upsert_tags(self, source: str, df: pd.DataFrame, kind: str = "api", rebuild_fts: bool = True) -> int:
        """Insert or update normalized tag rows for a source and optionally refresh FTS5."""
        norm = normalize_tags(df, source=source)
        if norm.empty:
            return 0

        now = self._now_iso()
        src = source.strip().lower()
        rows = list(
            zip(
                norm["source"],
                norm["name"],
                norm["canonical_category"],
                norm["raw_category"].astype(int),
                norm["post_count"].astype(int),
                norm["aliases"],
                norm["deprecated"].astype(int),
            )
        )

        with self.conn:
            self.conn.execute(
                "INSERT INTO sources (name, kind, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, updated_at=excluded.updated_at",
                (src, kind, now),
            )
            self.conn.executemany(
                "INSERT INTO tags (source, name, canonical_category, raw_category, post_count, aliases_text, deprecated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(source, name) DO UPDATE SET "
                "canonical_category=excluded.canonical_category, "
                "raw_category=excluded.raw_category, "
                "post_count=excluded.post_count, "
                "aliases_text=CASE WHEN excluded.aliases_text != '' THEN excluded.aliases_text ELSE tags.aliases_text END, "
                "deprecated=excluded.deprecated",
                rows,
            )
            if rebuild_fts:
                self.conn.execute("DELETE FROM tags_fts;")
                self.conn.execute(
                    "INSERT INTO tags_fts (name, aliases_text, source, canonical_category) "
                    "SELECT name, aliases_text, source, canonical_category FROM tags;"
                )
        return len(rows)

    def upsert_aliases(self, source: str, df: pd.DataFrame) -> int:
        """Insert or update alias edges for a source."""
        if df.empty:
            return 0
        src = source.strip().lower()
        ant_col = "antecedent_name" if "antecedent_name" in df.columns else "antecedent"
        con_col = "consequent_name" if "consequent_name" in df.columns else "consequent"
        statuses = df["status"].astype(str) if "status" in df.columns else ["active"] * len(df)
        rows = [
            (src, str(a).strip(), str(c).strip(), str(s).strip() or "active")
            for a, c, s in zip(df[ant_col], df[con_col], statuses)
            if str(a).strip() and str(c).strip()
        ]
        if not rows:
            return 0

        with self.conn:
            self.conn.executemany(
                "INSERT INTO aliases (source, antecedent, consequent, status) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(source, antecedent, consequent) DO UPDATE SET status=excluded.status",
                rows,
            )
        return len(rows)

    def upsert_implications(self, source: str, df: pd.DataFrame) -> int:
        """Insert or update tag implication edges for a source."""
        if df.empty:
            return 0
        src = source.strip().lower()
        ant_col = "antecedent_name" if "antecedent_name" in df.columns else "antecedent"
        con_col = "consequent_name" if "consequent_name" in df.columns else "consequent"
        statuses = df["status"].astype(str) if "status" in df.columns else ["active"] * len(df)
        rows = [
            (src, str(a).strip(), str(c).strip(), str(s).strip() or "active")
            for a, c, s in zip(df[ant_col], df[con_col], statuses)
            if str(a).strip() and str(c).strip()
        ]
        if not rows:
            return 0

        with self.conn:
            self.conn.executemany(
                "INSERT INTO implications (source, antecedent, consequent, status) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(source, antecedent, consequent) DO UPDATE SET status=excluded.status",
                rows,
            )
        return len(rows)

    def get_scrape_state(self, provider: str) -> dict | None:
        row = self.conn.execute(
            "SELECT provider, cursor, meta_json, updated_at FROM scrape_state WHERE provider = ?",
            (provider,),
        ).fetchone()
        if row is None:
            return None
        return {
            "provider": row["provider"],
            "cursor": row["cursor"],
            "meta": json.loads(row["meta_json"]),
            "updated_at": row["updated_at"],
        }

    def set_scrape_state(self, provider: str, cursor: str, meta: dict | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO scrape_state (provider, cursor, meta_json, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(provider) DO UPDATE SET cursor=excluded.cursor, meta_json=excluded.meta_json, updated_at=excluded.updated_at",
                (provider, str(cursor), json.dumps(meta or {}), self._now_iso()),
            )

    def clear_scrape_state(self, provider: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM scrape_state WHERE provider = ?", (provider,))

    def search_tags(
        self,
        query: str,
        source: str | None = None,
        category: str | None = None,
        limit: int = 25,
    ) -> list[dict]:
        """Search tags and aliases via FTS5 (with LIKE fallback for special-char queries)."""
        filters = []
        params: list = []
        if source:
            filters.append("t.source = ?")
            params.append(source.strip().lower())
        if category:
            filters.append("t.canonical_category = ?")
            params.append(category.strip().lower())

        where_extra = (" AND " + " AND ".join(filters)) if filters else ""
        expr = _fts5_query_expr(query)
        if expr:
            sql = (
                "SELECT t.source, t.name, t.canonical_category, t.raw_category, t.post_count, t.aliases_text AS aliases "
                "FROM tags_fts f "
                "JOIN tags t ON t.name = f.name AND t.source = f.source "
                f"WHERE tags_fts MATCH ?{where_extra} "
                "ORDER BY t.post_count DESC LIMIT ?"
            )
            try:
                rows = self.conn.execute(sql, [expr, *params, limit]).fetchall()
                if rows:
                    return [dict(r) for r in rows]
            except sqlite3.OperationalError:
                pass

        like_pattern = f"%{query.strip().lower()}%"
        sql_like = (
            "SELECT source, name, canonical_category, raw_category, post_count, aliases_text AS aliases "
            "FROM tags t "
            f"WHERE (LOWER(name) LIKE ? OR LOWER(aliases_text) LIKE ?){where_extra} "
            "ORDER BY post_count DESC LIMIT ?"
        )
        rows = self.conn.execute(sql_like, [like_pattern, like_pattern, *params, limit]).fetchall()
        return [dict(r) for r in rows]

    def load_tags_df(self, source: str | None = None, min_post_thresh: int = 0) -> pd.DataFrame:
        """Load tags back into a DataFrame sorted by post_count descending."""
        clauses = ["post_count >= ?"]
        params: list = [int(min_post_thresh)]
        if source:
            clauses.append("source = ?")
            params.append(source.strip().lower())
        sql = (
            "SELECT source, name, canonical_category, raw_category AS category, post_count, aliases_text AS aliases, deprecated "
            f"FROM tags WHERE {' AND '.join(clauses)} ORDER BY post_count DESC"
        )
        return pd.read_sql_query(sql, self.conn, params=params)

    def get_stats(self) -> dict:
        """Return per-source counts for tags, aliases, and implications."""
        tag_rows = self.conn.execute(
            "SELECT source, COUNT(*) AS cnt, MAX(post_count) AS max_posts FROM tags GROUP BY source"
        ).fetchall()
        alias_rows = self.conn.execute(
            "SELECT source, COUNT(*) AS cnt FROM aliases GROUP BY source"
        ).fetchall()
        imp_rows = self.conn.execute(
            "SELECT source, COUNT(*) AS cnt FROM implications GROUP BY source"
        ).fetchall()
        return {
            "db_path": str(self.db_path),
            "tags": {r["source"]: {"count": r["cnt"], "max_posts": r["max_posts"]} for r in tag_rows},
            "aliases": {r["source"]: r["cnt"] for r in alias_rows},
            "implications": {r["source"]: r["cnt"] for r in imp_rows},
        }

    def export_parquet(self, output_dir: str | Path) -> dict[str, str]:
        """Export tags, aliases, and implications tables to Parquet files."""
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        written: dict[str, str] = {}
        for table in ("tags", "aliases", "implications"):
            df = pd.read_sql_query(f"SELECT * FROM {table}", self.conn)
            target = out / f"{table}.parquet"
            df.to_parquet(target, index=False)
            written[table] = str(target)
        return written

    def import_parquet(self, parquet_dir: str | Path) -> dict[str, int]:
        """Load tags, aliases, and implications Parquet files into this store."""
        base = Path(parquet_dir)
        counts: dict[str, int] = {}

        tags_path = base / "tags.parquet"
        if tags_path.exists():
            tags_df = pd.read_parquet(tags_path)
            total = 0
            for src, group in tags_df.groupby("source"):
                if "aliases_text" in group.columns and "aliases" not in group.columns:
                    group = group.rename(columns={"aliases_text": "aliases"})
                total += self.upsert_tags(str(src), group, kind="parquet", rebuild_fts=False)
            if total:
                self.rebuild_fts()
            counts["tags"] = total

        aliases_path = base / "aliases.parquet"
        if aliases_path.exists():
            aliases_df = pd.read_parquet(aliases_path)
            total = 0
            for src, group in aliases_df.groupby("source"):
                total += self.upsert_aliases(str(src), group)
            counts["aliases"] = total

        imp_path = base / "implications.parquet"
        if imp_path.exists():
            imp_df = pd.read_parquet(imp_path)
            total = 0
            for src, group in imp_df.groupby("source"):
                total += self.upsert_implications(str(src), group)
            counts["implications"] = total

        return counts
