<p align="center">
  <img src="assets/banner.svg" alt="Booru Tag Processor banner" width="100%">
</p>

# Booru Tag Processor

Generate up-to-date tag autocomplete CSVs and wildcard packs for **A1111 / Forge / reForge**, **ComfyUI**, and **Krita AI Diffusion** from **Danbooru**, **e621**, **Gelbooru**, **Rule34**, **Yande.re**, and **Konachan**.

---

> [!TIP]
> **Just want the tag lists?** Download precompiled CSVs directly from **GitHub Releases**.

## Quick Start

### Windows (Easiest)
1. Double-click **`run.bat`** (requires Python 3.11+ or [`uv`](https://docs.astral.sh/uv/)).
2. In the `tagproc>` console that opens, type **`wizard`** and press Enter.
   - *(Tip: Pass `--update` to `run.bat --update` if you ever want to re-sync dependencies.)*

### Linux / macOS / Terminal
```bash
# With uv (recommended)
uv venv
uv pip install -e .
uv run tagproc --wizard

# Or with pip
python -m venv .venv
source .venv/bin/activate
pip install -e .
tagproc --wizard
```

### Recommended Wizard Choices
- **Sources:** Pick `(1) Danbooru`, `(2) e621`, or both (`1,2`) for the fastest builds with full alias support.
- **Danbooru User ID:** Press Enter to use `-1` (anonymous), or enter your Danbooru user ID if you have one.
- **Aliases:** `y` (recommended — lets autocomplete match common aliases to the canonical tag).
- **Krita AI CSV:** `y` if you use Krita AI Diffusion; otherwise `n`.
- **Minimum post count:** `25` (default) keeps the list clean and fast; lower it for obscure tags, or raise it (e.g. `100`) for a smaller file.

---

## Understanding Your Output Files

All generated tag lists are saved in **`output/tag_lists/`**:

- `danbooru_<date>.csv` — Danbooru tags
- `e621_<date>.csv` — e621 tags
- `danbooru_e621_merged_<date>.csv` — Combined list (when 2+ sources are selected)
- `krita_ai_compatible/Danbooru NSFW.csv` & `e621 NSFW.csv` — Formatted specifically for Krita AI Diffusion

---

## Using the Files in Your AI Image UI

- **A1111 / Forge / reForge (`a1111-sd-webui-tagcomplete`):**
  Copy your chosen `.csv` from `output/tag_lists/` into `webui/extensions/a1111-sd-webui-tagcomplete/tags/`, then select it under **Settings → Tag Autocomplete → Tag filename**.
- **ComfyUI:**
  - *ComfyUI-Custom-Scripts:* **Settings → pysssss → Manage custom words** → paste or load the CSV.
  - *comfy-ex-tagcomplete:* Place the CSV in `ComfyUI/custom_nodes/comfy-ex-tagcomplete/tags/` and select it under **Settings → jupo → tags file**.
- **Krita AI Diffusion:**
  Open **Settings → Interface → Tag Auto-Completion** → open the folder and drop in `Danbooru NSFW.csv` / `e621 NSFW.csv` from `output/tag_lists/krita_ai_compatible/`.
- **Wildcards (Dynamic Prompts / Impact Pack):**
  Run `tagproc export wildcards` (or `export wildcards` in the console) to generate `.txt` and `.yaml` packs in `output/wildcards/`, then copy them into your extension's `wildcards/` folder.

---

## Common Commands

You can run these either in the interactive `tagproc>` console or directly from your terminal (`tagproc <command>`):

| Command | What it does |
| :--- | :--- |
| `wizard` | Guided step-by-step tag list builder |
| `run [OPTIONS]` | Build tag lists non-interactively (e.g. `run --sites danbooru,e621 --min-posts 25 --krita`) |
| `export <target>` | Export `wildcards`, `budgeted-csv`, `split-csv`, `legacy-csv`, or `all` from your last build |
| `search <query>` | Search tags and aliases in your latest snapshot or CSV |

---

## Troubleshooting & Site Notes

- **Gelbooru and Rule34 are slow:** Their APIs do not sort tags by post count, so the scraper must download all tag pages before filtering by `--min-posts`. They also do not provide tag aliases.
- **Danbooru 1,000-page limit:** Standard offset pagination covers the top 1,000,000 tags (more than enough for `min_posts >= 25`). Use `--keyset` only if you need tags beyond page 1,000.
- **Customizing `blacklist.json`:** Edit `blacklist.json` in the project root (`dbr`, `e621`, `gelbooru`, `rule34`, `yandere`, and `konachan` arrays) to add or remove meta/junk tags filtered out during builds.

---

<details>
<summary><strong>Advanced Usage &amp; Developer Reference</strong></summary>

### Non-Interactive CLI

```bash
# Build Danbooru + e621 with Krita CSVs and Parquet export
tagproc run --sites danbooru,e621 --min-posts 25 --krita --parquet

# Validate a TOML profile without scraping
tagproc run --config .github/ci_default.toml --dry-run

# Export a 50k-row budgeted CSV or wildcard packs from the latest snapshot
tagproc export budgeted-csv --max-rows 50000
tagproc export wildcards --format both --top-n 500
```

#### Global Flags & Interactive Console
- `--wizard`: Launch the guided setup wizard directly
- `--verbose, -v`: Enable debug logging
- Console-only commands (`tagproc>`): `help`, `clear`, `exit` (`quit`, `q`)

#### `tagproc run` Flags
- `--sites, -s`: Comma-separated sites (`danbooru`, `e621`, `gelbooru`, `rule34`, `yandere`, `konachan`)
- `--merged-count`: `danbooru`, `e621`, or `sum`
- `--min-posts, -m`: Minimum post count threshold (default: `25`)
- `--aliases / --no-aliases`: Include tag aliases
- `--dbr-deleted-aliases / --no-dbr-deleted-aliases`: Include Danbooru deleted aliases (default: `true`)
- `--e6-pending-aliases / --no-e6-pending-aliases`: Include e621 pending aliases (default: `false`)
- `--e6-deleted-aliases / --no-e6-deleted-aliases`: Include e621 deleted aliases (default: `true`)
- `--krita / --no-krita`: Export Krita AI Diffusion CSVs
- `--danbooru-user-id`: Danbooru user ID for `User-Agent` header (default: `-1`)
- `--keyset / --no-keyset`: Use Danbooru keyset (`b{id}`) pagination with `search[post_count]` filter
- `--snapshot / --no-snapshot`: Persist SQLite FTS5 snapshot (default: `true`)
- `--parquet / --no-parquet`: Export Parquet snapshot files
- `--implications / --no-implications`: Fetch tag implications when saving snapshots
- `--exclude-categories`: Comma-separated canonical categories to exclude (e.g. `invalid,deprecated`)
- `--config, -c`: Base TOML profile path (`.github/ci_default.toml`)
- `--output-dir, -o`: Base output directory (default: `output/`)
- `--json-summary`: Print machine-readable JSON summary
- `--dry-run`: Validate and print resolved settings without scraping

#### `tagproc export` Flags
- `target`: `split-csv`, `budgeted-csv`, `legacy-csv`, `wildcards`, or `all` (default: `all`)
- `--snapshot, -d`: SQLite snapshot path
- `--output-dir, -o`: Base output directory (default: `output/`)
- `--out`: Explicit output file or directory
- `--min-posts, -m`: Minimum post count threshold (default: `25`)
- `--max-rows`: Row budget for `budgeted-csv` (default: `50000`)
- `--format`: Wildcard output format: `yaml`, `txt`, or `both` (default: `both`)
- `--top-n`: Optional per-category cap for wildcards
- `--krita`: Include Krita CSVs when exporting `legacy-csv` or `all`
- `--json-summary`: Print machine-readable JSON summary

#### `tagproc search` Flags
- `query`: Tag or alias search query
- `--snapshot, -d`: SQLite snapshot path
- `--file, -f`: Fallback CSV file to search
- `--output-dir, -o`: Base output directory (default: `output/`)
- `--source, -s`: Filter by source
- `--category, -c`: Filter by canonical category
- `--limit, -n`: Max results (default: `20`)
- `--json-summary`: Print JSON results

#### Environment Variables
Copy `.env.example` to `.env` (or let the wizard create/update `.env` automatically). Variables in `.env` at the project root are loaded on startup.

| Variable | Purpose |
| :--- | :--- |
| `DANBOORU_USER_ID` | User ID included in Danbooru API `User-Agent` header |
| `GELBOORU_API_KEY`, `GELBOORU_USER_ID` | Required Gelbooru DAPI credentials (from Gelbooru Account Options) |
| `RULE34_API_KEY`, `RULE34_USER_ID` | Required Rule34 DAPI credentials (from Rule34 Account Options) |

</details>