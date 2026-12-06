"""Guided interactive wizard that displays choices inline and waits for user input."""

import os
import sys
from typing import Callable

from prompt_toolkit import PromptSession
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel

from tagproc import save_dotenv_vars
from tagproc.config import (
    DEFAULTS,
    MERGE_ID_TO_NAME,
    dbr_headers as build_danbooru_headers,
)
from tagproc.log import console as default_console

_BUILD_SOURCES = {
    1: ("danbooru", "Danbooru   [green]\\[Fast][/green]  [cyan]tags, aliases, implications, tag_groups, Krita[/cyan]"),
    2: ("e621", "e621       [green]\\[Fast][/green]  [cyan]tags, aliases, implications, tag_groups, Krita[/cyan]"),
    3: ("gelbooru", "Gelbooru   [yellow]\\[Slow][/yellow]  [dim]tags only; requires API key[/dim]"),
    4: ("rule34", "Rule34     [yellow]\\[Slow][/yellow]  [dim]tags only; requires API key[/dim]"),
    5: ("yandere", "Yande.re   [green]\\[Fast][/green]  [cyan]tags, aliases[/cyan]"),
    6: ("konachan", "Konachan   [green]\\[Fast][/green]  [cyan]tags, aliases[/cyan]"),
}


def _parse_int_list(raw_text: str) -> list[int]:
    items = [int(x.strip()) for x in raw_text.split(",") if x.strip()]
    return sorted(dict.fromkeys(items))


def _clear_lines(count: int) -> None:
    """Move cursor up `count` lines and clear to end of screen without clearing the header."""
    if count > 0 and sys.stdout.isatty():
        sys.stdout.write(f"\x1b[{count}A\x1b[J")
        sys.stdout.flush()


def _ask_text(
    prompt_fn: Callable[[str], str] | None,
    out: Console,
    text: str,
    default,
    cast_func=str,
    required: bool = False,
    lowercase: bool = True,
    markup: bool = False,
    extra_clear_lines: int = 0,
):
    rendered = text if markup else f"[bold]{escape(text)}[/bold]"
    out.print(f"\n{rendered}")
    label = "Selection: " if required else f"(Default = {default}): "
    prompt_session = PromptSession() if prompt_fn is None else None
    retry_lines = 0

    def _finish_clear() -> None:
        if prompt_fn is None:
            lines_to_clear = 1 + (text.count("\n") + 1) + 1 + extra_clear_lines + retry_lines
            _clear_lines(lines_to_clear)

    while True:
        if prompt_fn is None:
            raw = prompt_session.prompt(label).strip()
        else:
            raw = prompt_fn(label).strip()
        if lowercase:
            raw = raw.lower()

        if raw == "":
            if not required:
                _finish_clear()
                return default
            out.print("[red]Please enter a selection.[/red]")
            retry_lines += 2
            continue
        try:
            parsed = cast_func(raw)
            _finish_clear()
            return parsed
        except ValueError as exc:
            if required:
                out.print(f"[red]{exc}[/red]")
                retry_lines += 2
                continue
            out.print(f"[yellow]Invalid input. Using default: {default}[/yellow]")
            retry_lines += 1
            _finish_clear()
            return default


def _ask_yes_no(prompt_fn: Callable[[str], str] | None, out: Console, text: str, default: str) -> str:
    hint = "[Y/n]" if default == "y" else "[y/N]"
    val = _ask_text(prompt_fn, out, f"{text} {hint}", default, str)
    return "y" if val in ("y", "ye", "yes", "1", "true") else "n"


def _parse_build_sources(raw_text: str) -> list[str]:
    cleaned = raw_text.strip().lower()
    if cleaned == "all":
        return [info[0] for _, info in sorted(_BUILD_SOURCES.items())]
    nums = _parse_int_list(cleaned)
    if not nums or any(n not in _BUILD_SOURCES for n in nums):
        raise ValueError("Enter number(s) from 1-6 (e.g. '1,2') or 'all'.")
    return [_BUILD_SOURCES[n][0] for n in nums]


def run_wizard(console: Console | None = None, prompt_fn: Callable[[str], str] | None = None) -> dict:
    """Run the guided inline wizard and return a settings dict."""
    out = console or default_console

    source_lines = "\n".join(f"  ({k}) {desc}" for k, (_, desc) in sorted(_BUILD_SOURCES.items()))
    out.print(
        Panel.fit(
            "[green]Fast:[/green] Danbooru & e621 — full tags, aliases, implications, Krita\n"
            "[yellow]Slow:[/yellow] Gelbooru & Rule34 — scan all pages, no aliases (avoid unless needed)",
            title="[bold cyan]Tip[/bold cyan]",
            title_align="left",
            border_style="dim",
            padding=(0, 1),
        )
    )
    selected_sites = _ask_text(
        prompt_fn,
        out,
        f"[bold]Select source(s) (comma-separated numbers, or 'all'):[/bold]\n{source_lines}",
        None,
        _parse_build_sources,
        required=True,
        markup=True,
        extra_clear_lines=4,
    )

    source_options: dict[str, dict] = {}
    dbr_headers = None
    dbr_deleted = "n"
    e6_pending = "n"
    e6_deleted = "n"
    create_krita = "n"
    dbr_keyset = False
    any_aliases = "n"

    # Per-source configuration prompts
    if "danbooru" in selected_sites:
        env_dbr_uid = os.getenv("DANBOORU_USER_ID", "").strip()
        try:
            default_dbr_uid = int(env_dbr_uid) if env_dbr_uid else -1
        except ValueError:
            default_dbr_uid = -1
        uid = _ask_text(prompt_fn, out, "[Danbooru] User ID", default_dbr_uid, int)
        if not env_dbr_uid and uid != -1:
            save_dotenv_vars({"DANBOORU_USER_ID": str(uid)})
        dbr_headers = build_danbooru_headers(uid)
        dbr_aliases = _ask_yes_no(prompt_fn, out, "[Danbooru] Include alias tags?", DEFAULTS["incl_aliases"])
        if dbr_aliases == "y":
            any_aliases = "y"
            dbr_deleted = _ask_yes_no(prompt_fn, out, "[Danbooru] Include deleted aliases?", DEFAULTS["dbr_incl_deleted_alias"])
        dbr_krita = _ask_yes_no(prompt_fn, out, "[Danbooru] Create Krita AI CSV?", DEFAULTS["create_krita_csv"])
        if dbr_krita == "y":
            create_krita = "y"
        dbr_keyset = _ask_yes_no(prompt_fn, out, "[Danbooru] Use keyset (b{id}) pagination?", "n") == "y"
        source_options["danbooru"] = {
            "incl_aliases": dbr_aliases,
            "dbr_incl_deleted_alias": dbr_deleted,
            "create_krita_csv": dbr_krita,
        }

    if "e621" in selected_sites:
        e6_aliases = _ask_yes_no(prompt_fn, out, "[e621] Include alias tags?", DEFAULTS["incl_aliases"])
        if e6_aliases == "y":
            any_aliases = "y"
            e6_pending = _ask_yes_no(prompt_fn, out, "[e621] Include pending aliases?", DEFAULTS["e6_incl_pending_alias"])
            e6_deleted = _ask_yes_no(prompt_fn, out, "[e621] Include deleted aliases?", DEFAULTS["e6_incl_deleted_alias"])
        e6_krita = _ask_yes_no(prompt_fn, out, "[e621] Create Krita AI CSV?", DEFAULTS["create_krita_csv"])
        if e6_krita == "y":
            create_krita = "y"
        source_options["e621"] = {
            "incl_aliases": e6_aliases,
            "e6_incl_pending_alias": e6_pending,
            "e6_incl_deleted_alias": e6_deleted,
            "create_krita_csv": e6_krita,
        }

    for moe_site, label in (("yandere", "Yande.re"), ("konachan", "Konachan")):
        if moe_site in selected_sites:
            moe_aliases = _ask_yes_no(prompt_fn, out, f"[{label}] Include alias tags?", DEFAULTS["incl_aliases"])
            if moe_aliases == "y":
                any_aliases = "y"
            source_options[moe_site] = {"incl_aliases": moe_aliases}

    for dapi_site, label in (("gelbooru", "Gelbooru"), ("rule34", "Rule34")):
        if dapi_site in selected_sites:
            env_prefix = dapi_site.upper()
            env_uid = os.getenv(f"{env_prefix}_USER_ID", "").strip()
            env_key = os.getenv(f"{env_prefix}_API_KEY", "").strip()
            uid_val = env_uid or _ask_text(
                prompt_fn,
                out,
                f"[{label}] API User ID (from account options)",
                None,
                str,
                required=True,
                lowercase=False,
            )
            key_val = env_key or _ask_text(
                prompt_fn,
                out,
                f"[{label}] API Key (from account options)",
                None,
                str,
                required=True,
                lowercase=False,
            )
            opts: dict[str, str] = {f"{dapi_site}_user_id": uid_val, f"{dapi_site}_api_key": key_val}
            env_updates: dict[str, str] = {}
            if not env_uid:
                env_updates[f"{env_prefix}_USER_ID"] = uid_val
            if not env_key:
                env_updates[f"{env_prefix}_API_KEY"] = key_val
            if env_updates:
                save_dotenv_vars(env_updates)
            source_options[dapi_site] = opts

    # Merge prompt when 2+ sources are selected
    merge_sources: list[str] = []
    merge_mode = "sum"
    merged_type = DEFAULTS["merged_post_count_type"]
    if len(selected_sites) >= 2 and _ask_yes_no(prompt_fn, out, "Create a merged tag list?", "y") == "y":
        if len(selected_sites) == 2:
            merge_sources = list(selected_sites)
        else:
            indexed = {i + 1: s for i, s in enumerate(selected_sites)}
            sub_lines = "\n".join(f"  ({i}) {s}" for i, s in indexed.items())

            def _parse_merge_subset(raw_text: str) -> list[str]:
                if raw_text.strip().lower() == "all":
                    return list(selected_sites)
                picks = _parse_int_list(raw_text)
                if len(picks) < 2 or any(p not in indexed for p in picks):
                    raise ValueError("Pick at least 2 source numbers or 'all'.")
                return [indexed[p] for p in picks]

            merge_sources = _ask_text(
                prompt_fn,
                out,
                f"Which selected sources should be merged? (comma-separated or 'all'):\n{sub_lines}",
                list(selected_sites),
                _parse_merge_subset,
            )

        if set(merge_sources) == {"danbooru", "e621"}:
            merged_type = _ask_text(
                prompt_fn,
                out,
                "Merged list post count mode:\n  (1) Danbooru\n  (2) e621\n  (3) Sum of both",
                DEFAULTS["merged_post_count_type"],
                int,
            )
            merge_mode = MERGE_ID_TO_NAME.get(merged_type, "sum")
        else:
            m_choice = _ask_text(
                prompt_fn,
                out,
                "Merged list post count mode:\n  (1) Sum across sources\n  (2) First source\n  (3) Max",
                1,
                int,
            )
            merge_mode = {1: "sum", 2: "first", 3: "max"}.get(m_choice, "sum")

    min_post_thresh = _ask_text(
        prompt_fn,
        out,
        "Minimum number of posts for a tag to be kept",
        DEFAULTS["min_post_thresh"],
        int,
    )

    save_snapshot = True
    save_parquet = False
    has_graph_provider = any(s in ("danbooru", "e621") for s in selected_sites)
    incl_implications = has_graph_provider
    incl_tag_groups = has_graph_provider
    exclude_categories: list[str] = []
    output_dir: str | None = None
    if _ask_yes_no(
        prompt_fn,
        out,
        "Configure advanced options (snapshot, parquet, implications, tag_groups, exclude categories, output dir)?",
        "n",
    ) == "y":
        save_snapshot = _ask_yes_no(prompt_fn, out, "Persist SQLite FTS5 snapshot?", "y") == "y"
        save_parquet = _ask_yes_no(prompt_fn, out, "Export Parquet snapshot files?", "n") == "y"
        if has_graph_provider and (save_snapshot or save_parquet):
            incl_implications = _ask_yes_no(prompt_fn, out, "Also fetch tag implications for snapshot?", "y") == "y"
            incl_tag_groups = _ask_yes_no(prompt_fn, out, "Fetch curated wiki tag_groups for snapshot?", "y") == "y"
        else:
            incl_implications = False
            incl_tag_groups = False
        excl_raw = _ask_text(prompt_fn, out, "Exclude categories (comma-separated, or Enter for none)", "", str)
        exclude_categories = [c.strip().lower() for c in excl_raw.split(",") if c.strip()]
        out_raw = _ask_text(
            prompt_fn,
            out,
            "Output directory (Enter for default 'output/')",
            "",
            str,
            lowercase=False,
        )
        output_dir = out_raw or None

    # Map legacy choice_site for single-site or Danbooru+e621 callers
    if selected_sites == ["danbooru"]:
        choice_site = 1
    elif selected_sites == ["e621"]:
        choice_site = 2
    elif selected_sites == ["danbooru", "e621"]:
        choice_site = 3
    elif selected_sites == ["gelbooru"]:
        choice_site = 4
    else:
        choice_site = 5

    return {
        "choice_site": choice_site,
        "sites_list": selected_sites,
        "extra_sites": [s for s in selected_sites if s not in ("danbooru", "e621", "gelbooru")],
        "source_options": source_options,
        "merge_sources": merge_sources,
        "merge_mode": merge_mode,
        "merged_post_count_type": merged_type,
        "min_post_thresh": min_post_thresh,
        "incl_aliases": any_aliases,
        "dbr_incl_deleted_alias": dbr_deleted,
        "e6_incl_pending_alias": e6_pending,
        "e6_incl_deleted_alias": e6_deleted,
        "create_krita_csv": create_krita,
        "dbr_headers": dbr_headers,
        "save_snapshot": save_snapshot,
        "save_parquet": save_parquet,
        "dbr_keyset": dbr_keyset,
        "incl_implications": incl_implications,
        "incl_tag_groups": incl_tag_groups,
        "exclude_categories": exclude_categories,
        "output_dir": output_dir,
    }
