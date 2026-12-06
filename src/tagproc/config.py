"""Configuration constants, TOML profile serialization, and build settings."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import tomllib

from tagproc import project_root

E621_BASE_URL = "https://e621.net/db_exports.json"  # come in csv format compressed in gz file
E621_HEADERS = {"User-Agent": "BooruTagProcessor"}

DBR_BASE_URL = "https://danbooru.donmai.us/tags.json?limit=1000&search[hide_empty]=yes&search[is_deprecated]=no&search[order]=count"  # 1000 is upper limit
DBR_ALIAS_URL = "https://danbooru.donmai.us/tag_aliases.json?commit=Search&limit=1000&search[order]=tag_count"  # 1000
DBR_IMPLICATIONS_URL = "https://danbooru.donmai.us/tag_implications.json?limit=1000&search[order]=tag_count"  # 1000
DBR_TAG_GROUPS_URL = "https://danbooru.donmai.us/wiki_pages.json?limit=1000&search[title_ilike]=tag_group:*"
E621_TAG_GROUPS_INDEX_ID = 1671

DBR_TARGETS = {
    1: {"name": "Tags", "url": DBR_BASE_URL},
    2: {"name": "Aliases", "url": DBR_ALIAS_URL},
    3: {"name": "Implications", "url": DBR_IMPLICATIONS_URL},
}

GELBOORU_BASE_URL = "https://gelbooru.com/index.php"

DEFAULTS = {
    "choice_site": 3,
    "merged_post_count_type": 3,  # 1: Danbooru, 2: e621, 3: Sum of Both
    "min_post_thresh": 25,
    "incl_aliases": "y",
    "dbr_incl_deleted_alias": "y",
    "e6_incl_pending_alias": "n",
    "e6_incl_deleted_alias": "y",
    "create_krita_csv": "n",
}

ALL_SITES = ("danbooru", "e621", "gelbooru", "rule34", "yandere", "konachan")
MERGE_ID_TO_NAME = {1: "danbooru", 2: "e621", 3: "sum"}
MERGED_COUNT_MODES = {"danbooru": 1, "e621": 2, "sum": 3, "first": 1, "max": 3}
_SITE_ALIASES = {"1": ("danbooru",), "2": ("e621",), "3": ("danbooru", "e621"), "both": ("danbooru", "e621"), "4": ("gelbooru",)}


def default_output_dir(output_dir: str | Path | None = None, root: Path | None = None) -> Path:
    """Resolve explicit output directory or fall back to `<root>/output`."""
    if output_dir:
        return Path(output_dir)
    return (root if root is not None else project_root()) / "output"


def dbr_headers(user_id: int = -1) -> dict[str, str]:
    """Build the Danbooru User-Agent header including user ID."""
    return {"User-Agent": f"BooruTagProcessor (user #{user_id})"}


def parse_sites_list(sites: str) -> list[str]:
    """Parse comma-separated site names or legacy numeric shortcuts into canonical site names."""
    tokens = [part.strip().lower() for part in sites.split(",") if part.strip()]
    if not tokens:
        raise ValueError("At least one site must be specified.")
    resolved: list[str] = []
    for tok in tokens:
        if tok in _SITE_ALIASES:
            resolved.extend(_SITE_ALIASES[tok])
        elif tok in ALL_SITES:
            resolved.append(tok)
        else:
            raise ValueError(
                f"Unsupported site selection '{sites}'. Use any combination of: {', '.join(ALL_SITES)}."
            )
    return list(dict.fromkeys(resolved))


def parse_sites(sites: str) -> int:
    """Parse site flag or comma-separated names into legacy choice_site (1-4) or 5 for extra/mixed providers."""
    resolved = parse_sites_list(sites)
    if resolved == ["danbooru"]:
        return 1
    if resolved == ["e621"]:
        return 2
    if set(resolved) == {"danbooru", "e621"}:
        return 3
    if resolved == ["gelbooru"]:
        return 4
    return 5


def parse_merge_mode(mode: str | int) -> int:
    """Resolve merged post-count mode from name or integer (1, 2, 3)."""
    if isinstance(mode, int):
        if mode in (1, 2, 3):
            return mode
        raise ValueError(f"Invalid merged_post_count_type '{mode}'. Expected 1, 2, or 3.")
    cleaned = str(mode).strip().lower()
    if cleaned in ("1", "2", "3"):
        return int(cleaned)
    if cleaned in MERGED_COUNT_MODES:
        return MERGED_COUNT_MODES[cleaned]
    raise ValueError(f"Invalid merged count mode '{mode}'. Use danbooru, e621, sum, first, or max.")


@dataclass
class BuildConfig:
    """Validated build settings for tag-list generation."""

    sites: str = "danbooru,e621"
    merge_mode: str = "sum"
    min_posts: int = DEFAULTS["min_post_thresh"]
    aliases: bool = True
    dbr_deleted_aliases: bool = True
    e6_pending_aliases: bool = False
    e6_deleted_aliases: bool = True
    krita: bool = False
    danbooru_user_id: int = -1
    keyset: bool = False
    snapshot: bool = True
    parquet: bool = False
    implications: bool = False
    tag_groups: bool = True
    exclude_categories: list[str] = field(default_factory=list)
    output_dir: str | None = None

    @property
    def sites_list(self) -> list[str]:
        return parse_sites_list(self.sites)

    @property
    def choice_site(self) -> int:
        return parse_sites(self.sites)

    @property
    def merged_post_count_type(self) -> int:
        return parse_merge_mode(self.merge_mode)

    def to_settings(self) -> dict:
        """Convert to the settings dict expected by provider functions."""
        sites = self.sites_list
        choice = self.choice_site
        yn = lambda flag: "y" if flag else "n"
        has_alias_site = any(s in ("danbooru", "e621", "yandere", "konachan") for s in sites)
        has_krita_site = any(s in ("danbooru", "e621") for s in sites)
        mode_str = str(self.merge_mode).strip().lower()
        mode_norm = {"1": "danbooru", "2": "e621", "3": "sum"}.get(mode_str, mode_str)
        return {
            "choice_site": choice,
            "sites_list": sites,
            "extra_sites": [s for s in sites if s not in ("danbooru", "e621", "gelbooru")],
            "merge_sources": list(sites) if len(sites) >= 2 else [],
            "merge_mode": mode_norm,
            "merged_post_count_type": self.merged_post_count_type,
            "min_post_thresh": int(self.min_posts),
            "incl_aliases": yn(self.aliases) if has_alias_site else "n",
            "dbr_incl_deleted_alias": yn(self.dbr_deleted_aliases) if "danbooru" in sites else "n",
            "e6_incl_pending_alias": yn(self.e6_pending_aliases) if "e621" in sites else "n",
            "e6_incl_deleted_alias": yn(self.e6_deleted_aliases) if "e621" in sites else "n",
            "create_krita_csv": yn(self.krita) if has_krita_site else "n",
            "dbr_headers": dbr_headers(self.danbooru_user_id) if "danbooru" in sites else None,
            "dbr_keyset": bool(self.keyset),
            "save_snapshot": bool(self.snapshot),
            "save_parquet": bool(self.parquet),
            "incl_implications": bool(self.implications),
            "incl_tag_groups": bool(self.tag_groups),
            "exclude_categories": [c.strip().lower() for c in self.exclude_categories if c.strip()],
            "output_dir": str(default_output_dir(self.output_dir)),
        }

    def to_toml(self) -> str:
        """Serialize configuration to TOML format."""
        out_line = f"output_dir = {json.dumps(self.output_dir)}\n" if self.output_dir else ""
        excl_line = (
            f"exclude_categories = [{', '.join(json.dumps(c) for c in self.exclude_categories)}]\n"
            if self.exclude_categories
            else ""
        )
        return (
            "[build]\n"
            f'sites = "{self.sites}"\n'
            f'merge_mode = "{self.merge_mode}"\n'
            f"min_posts = {self.min_posts}\n"
            f"aliases = {str(self.aliases).lower()}\n"
            f"dbr_deleted_aliases = {str(self.dbr_deleted_aliases).lower()}\n"
            f"e6_pending_aliases = {str(self.e6_pending_aliases).lower()}\n"
            f"e6_deleted_aliases = {str(self.e6_deleted_aliases).lower()}\n"
            f"krita = {str(self.krita).lower()}\n"
            f"danbooru_user_id = {self.danbooru_user_id}\n"
            f"keyset = {str(self.keyset).lower()}\n"
            f"snapshot = {str(self.snapshot).lower()}\n"
            f"parquet = {str(self.parquet).lower()}\n"
            f"implications = {str(self.implications).lower()}\n"
            f"tag_groups = {str(self.tag_groups).lower()}\n"
            f"{excl_line}"
            f"{out_line}"
        )

    @classmethod
    def from_toml(cls, path: str | Path) -> "BuildConfig":
        """Load a BuildConfig from a TOML file."""
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        section = data.get("build", data)
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in section.items() if k in valid_fields}
        cfg = cls(**filtered)
        # Validate eagerly
        _ = cfg.choice_site
        _ = cfg.merged_post_count_type
        return cfg
