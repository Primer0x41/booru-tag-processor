"""Configuration constants, TOML profile serialization, and build settings."""

from dataclasses import dataclass, field
from pathlib import Path
import tomllib

from tagproc import project_root

E621_BASE_URL = "https://e621.net/db_exports.json"  # come in csv format compressed in gz file
E621_HEADERS = {"User-Agent": "BooruTagProcessor"}

DBR_BASE_URL = "https://danbooru.donmai.us/tags.json?limit=1000&search[hide_empty]=yes&search[is_deprecated]=no&search[order]=count"  # 1000 is upper limit
DBR_ALIAS_URL = "https://danbooru.donmai.us/tag_aliases.json?commit=Search&limit=1000&search[order]=tag_count"  # 1000
DBR_IMPLICATIONS_URL = "https://danbooru.donmai.us/tag_implications.json?limit=1000&search[order]=tag_count"  # 1000
DBR_POSTS_URL = "https://danbooru.donmai.us/posts.json?limit=200"  # 200 is upper limit
DBR_ARTISTS_URL = "https://danbooru.donmai.us/artists.json?limit=1000&search[order]=post_count"  # 1000 is upper limit
DBR_POOLS_URL = "https://danbooru.donmai.us/pools.json?limit=1000&search[order]=post_count"  # 1000 is upper limit
DBR_COMMENTS_URL = "https://danbooru.donmai.us/comments.json?limit=1000&search[order]=post_id"  # 1000 is upper limit
DBR_NOTES_URL = "https://danbooru.donmai.us/notes.json?limit=1000&search[order]=post_id"  # 1000 is upper limit
DBR_WIKI_PAGES_URL = "https://danbooru.donmai.us/wiki_pages.json?limit=1000&search[order]=title"  # 1000 is upper limit
DBR_USERS_URL = "https://danbooru.donmai.us/users.json?limit=1000&search[order]=name"  # 1000 is upper limit

DBR_TARGETS = {
    1: {
        "name": "Tags",
        "url": DBR_BASE_URL,
        "note": "(Suggested; normal mode builds tag lists from this)",
        "suggested": True,
    },
    2: {
        "name": "Aliases",
        "url": DBR_ALIAS_URL,
        "note": "(Suggested; normal mode builds tag lists from this)",
        "suggested": True,
    },
    3: {
        "name": "Implications",
        "url": DBR_IMPLICATIONS_URL,
        "note": "",
        "suggested": True,
    },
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

SITE_LABELS = {1: "danbooru", 2: "e621", 3: "both", 4: "gelbooru"}
MERGED_COUNT_MODES = {"danbooru": 1, "e621": 2, "sum": 3}
EXTRA_PROVIDERS = ("rule34", "yandere", "konachan")


def dbr_headers(user_id: int = -1) -> dict[str, str]:
    """Build the Danbooru User-Agent header including user ID."""
    return {"User-Agent": f"BooruTagProcessor (user #{user_id})"}


def parse_sites(sites: str) -> int:
    """Parse site flag or comma-separated names into legacy choice_site (1-4) or 5 for extra providers."""
    tokens = [part.strip().lower() for part in sites.split(",") if part.strip()]
    if not tokens:
        raise ValueError("At least one site must be specified.")
    if tokens == ["1"] or tokens == ["danbooru"]:
        return 1
    if tokens == ["2"] or tokens == ["e621"]:
        return 2
    if tokens in (["3"], ["both"], ["danbooru", "e621"], ["e621", "danbooru"]):
        return 3
    if tokens == ["4"] or tokens == ["gelbooru"]:
        return 4
    if all(tok in EXTRA_PROVIDERS for tok in tokens):
        return 5
    raise ValueError(
        f"Unsupported site selection '{sites}'. Use danbooru, e621, both, gelbooru, or {', '.join(EXTRA_PROVIDERS)}."
    )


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
    raise ValueError(f"Invalid merged count mode '{mode}'. Use danbooru, e621, or sum.")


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
    exclude_categories: list[str] = field(default_factory=list)
    output_dir: str | None = None

    @property
    def choice_site(self) -> int:
        return parse_sites(self.sites)

    @property
    def merged_post_count_type(self) -> int:
        return parse_merge_mode(self.merge_mode)

    def to_settings(self) -> dict:
        """Convert to the settings dict expected by provider functions."""
        choice = self.choice_site
        yn = lambda flag: "y" if flag else "n"
        is_gb = choice == 4
        extra_sites = [s.strip().lower() for s in self.sites.split(",") if s.strip()] if choice == 5 else []
        return {
            "option_type": "normal",
            "choice_site": choice,
            "extra_sites": extra_sites,
            "merged_post_count_type": self.merged_post_count_type,
            "min_post_thresh": int(self.min_posts),
            "incl_aliases": "n" if is_gb else yn(self.aliases),
            "dbr_incl_deleted_alias": "n" if is_gb else yn(self.dbr_deleted_aliases),
            "e6_incl_pending_alias": "n" if is_gb else yn(self.e6_pending_aliases),
            "e6_incl_deleted_alias": "n" if is_gb else yn(self.e6_deleted_aliases),
            "create_krita_csv": "n" if is_gb else yn(self.krita),
            "dbr_headers": dbr_headers(self.danbooru_user_id) if choice in (1, 3) else None,
            "dbr_keyset": bool(self.keyset),
            "save_snapshot": bool(self.snapshot),
            "save_parquet": bool(self.parquet),
            "incl_implications": bool(self.implications),
            "exclude_categories": [c.strip().lower() for c in self.exclude_categories if c.strip()],
            "output_dir": self.output_dir or str(project_root() / "output"),
        }

    def to_toml(self) -> str:
        """Serialize configuration to TOML format."""
        out_line = f'output_dir = "{self.output_dir}"\n' if self.output_dir else ""
        excl_line = (
            f"exclude_categories = [{', '.join(f'\"{c}\"' for c in self.exclude_categories)}]\n"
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
