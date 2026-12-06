# Advanced Usage & Developer Reference

## Table of Contents

- [Advanced Usage \& Developer Reference](#advanced-usage--developer-reference)
  - [Table of Contents](#table-of-contents)
  - [1. How Booru Tag Processor Works](#1-how-booru-tag-processor-works)
  - [2. Scraping \& Building Snapshots](#2-scraping--building-snapshots)
    - [Provider Capabilities](#provider-capabilities)
    - [Command Flags](#command-flags)
      - [Source \& Filtering](#source--filtering)
      - [Aliases \& Relations](#aliases--relations)
      - [Output, Pagination \& Automation](#output-pagination--automation)
      - [Examples](#examples)
  - [3. Exporting CSVs](#3-exporting-csvs)
    - [Export Targets](#export-targets)
    - [Common Flags](#common-flags)
      - [Examples](#examples-1)
  - [4. Exporting Wildcards](#4-exporting-wildcards)
    - [Filter Types](#filter-types)
    - [Wildcard Flags](#wildcard-flags)
      - [Examples](#examples-2)
  - [5. Reusable Wildcard Packs](#5-reusable-wildcard-packs)
    - [Step 1: Create a YAML Spec File](#step-1-create-a-yaml-spec-file)
    - [Step 2: Export Your Packs](#step-2-export-your-packs)
    - [Multiple Packs \& Selective Export](#multiple-packs--selective-export)
  - [6. Searching Your Snapshot](#6-searching-your-snapshot)
      - [Examples](#examples-3)
  - [7. Interactive Console \& Global Flags](#7-interactive-console--global-flags)
  - [8. Config Profiles \& Environment Variables](#8-config-profiles--environment-variables)
    - [Config Profiles](#config-profiles)
    - [Environment Variables](#environment-variables)

---

## 1. How Booru Tag Processor Works

1. **Build your tag lists (`tagproc run` or `tagproc wizard`):** Booru Tag Processor downloads tags and aliases (plus `implications` and `tag_groups` for Danbooru and e621), **immediately saves CSV files** to `output/tag_lists/` (and Krita CSVs if `--krita` is enabled), and—unless `--no-snapshot` is passed—stores a local database at `output/snapshots/snapshot_latest.sqlite`.
2. **Export or search offline (`tagproc export` or `tagproc search`):** Reads that local database **without needing internet access** to create custom wildcard packs, trimmed CSVs, or quick tag searches anytime.

> Booru tags use **lowercase and underscores** instead of spaces (`blue_archive`, `blonde_hair`, `reimu_hakurei`).

[↑ Back to top](#table-of-contents)

---

## 2. Scraping & Building Snapshots

### Provider Capabilities
| Provider | Tags & Categories | Aliases | Implications | Tag Groups |
| :--- | :---: | :---: | :---: | :---: |
| `danbooru` | ✅ | ✅ | ✅ | ✅ |
| `e621` | ✅ | ✅ | ✅ | ✅ |
| `gelbooru`, `rule34` | ✅ | ❌ | ❌ | ❌ |
| `yandere`, `konachan` | ✅ | ✅ | ❌ | ❌ |

### Command Flags

#### Source & Filtering
| Flag | Default | Description |
| :--- | :--- | :--- |
| `-s` / `--sites` | `danbooru,e621` | Comma-separated sites (`danbooru`, `e621`, `gelbooru`, `rule34`, `yandere`, `konachan`, or `both`) |
| `--merged-count` | `sum` | Post-count strategy when merging Danbooru and e621: `danbooru`, `e621`, or `sum` |
| `-m` / `--min-posts` | `25` | Drops tags with fewer than `N` posts (higher = smaller, cleaner lists) |
| `--exclude-categories` | *(none)* | Categories removed from CSV exports (`general`, `artist`, `contributor`, `copyright`, `character`, `species`, `meta`, `lore`, `invalid`). Kept in snapshot (`e621`, `gelbooru`, and `rule34` skip `invalid` during fetch). |

#### Aliases & Relations
| Flag | Default | Description |
| :--- | :--- | :--- |
| `--[no-]aliases` | `true` | Include tag aliases so UIs match old/alternate names (ignored on Gelbooru/Rule34) |
| `--[no-]dbr-deleted-aliases` | `true` | Include Danbooru `deleted` aliases alongside `active` aliases |
| `--[no-]e6-pending-aliases` | `false` | Include unapproved `pending` e621 aliases |
| `--[no-]e6-deleted-aliases` | `true` | Include `deleted` e621 aliases |
| `--[no-]implications` | `false` | Fetch parent-child tag links when saving snapshots (needed for `series:`, `species:`, `root:` wildcards; adds ~1–2 min on Danbooru). Default `true` in `wizard` for Danbooru/e621. |
| `--[no-]tag-groups` | `true` | Fetch curated wiki `tag_groups` for Danbooru/e621 when saving snapshots (needed for `group:` wildcards) |

#### Output, Pagination & Automation
| Flag | Default | Description |
| :--- | :--- | :--- |
| `--[no-]krita` | `false` | Also write Krita AI Diffusion CSVs (`output/tag_lists/krita_ai_compatible/`) |
| `--[no-]snapshot` | `true` | Save SQLite FTS5 snapshot (`output/snapshots/snapshot_latest.sqlite`) |
| `--[no-]parquet` | `false` | Also export snapshot tables as `.parquet` files |
| `--danbooru-user-id` | `-1` | Numeric user ID sent in the Danbooru `User-Agent` header |
| `--[no-]keyset` | `false` | Use Danbooru `b{id}` keyset pagination to bypass the 1,000-page cap (for low `--min-posts` scrapes) |
| `-o` / `--output-dir` | `output/` | Base folder for `tag_lists/`, `snapshots/`, and `wildcards/` |
| `-c` / `--config` | *(none)* | Load base settings from a TOML file (CLI flags override file values) |
| `--dry-run` | `false` | Validate settings and print resolved config without scraping |
| `--json-summary` | `false` | Print machine-readable JSON summary (for CI/scripts) |

#### Examples
```bash
# Standard build with tag implications enabled (needed for series/species/root wildcards)
tagproc run --sites danbooru,e621 --min-posts 25 --implications

# Merge using Danbooru post counts and drop invalid/deprecated/meta tags from CSVs
tagproc run --sites danbooru,e621 --merged-count danbooru --exclude-categories invalid,deprecated,meta

# Scrape deeper than 1,000 pages on Danbooru using keyset pagination and a User ID
tagproc run --sites danbooru --min-posts 5 --keyset --danbooru-user-id 123456

# Fast e621 build skipping aliases and wiki tag_groups, with Parquet and Krita CSVs
tagproc run --sites e621 --no-aliases --no-tag-groups --parquet --krita

# Customize alias filters across Danbooru and e621
tagproc run --sites danbooru,e621 --no-dbr-deleted-aliases --e6-pending-aliases --no-e6-deleted-aliases

# Write all outputs to a custom folder and print a JSON summary
tagproc run --sites danbooru --output-dir D:/booru_data --json-summary

# Validate a TOML profile and print resolved settings without scraping
tagproc run --config .github/ci_default.toml --dry-run
```

[↑ Back to top](#table-of-contents)

---

## 3. Exporting CSVs

### Export Targets
| Target | Output | Description |
| :--- | :--- | :--- |
| `split-csv` | `output/compiled/split/*.csv` | Separate CSV per canonical category |
| `budgeted-csv` | `output/compiled/budgeted_top<N>.csv` | Single merged CSV capped at `--max-rows`, sorted by post count |
| `legacy-csv` | `output/tag_lists/*.csv` | Standard site/merged CSVs (plus Krita CSVs if `--krita` is passed) |
| `wildcards` | `output/wildcards/` | Dynamic Prompts / Impact Pack `.txt` and `.yaml` files |
| `all` *(default)* | `output/compiled/` | Runs all four targets above in one pass |

### Common Flags
| Flag | Default | Description |
| :--- | :--- | :--- |
| `-d` / `--snapshot` | `snapshot_latest.sqlite` | Explicit `.sqlite` snapshot file to read from |
| `-o` / `--output-dir` | `output/` | Base output folder used when `--out` is omitted |
| `--out` | *(by target)* | Exact output file (`budgeted-csv`) or directory (`split-csv`, `legacy-csv`, `wildcards`, `all`) |
| `-m` / `--min-posts` | `25` | Minimum post count required for a tag to be included |
| `--max-rows` | `50000` | Maximum row count for `budgeted-csv` (keeps highest post counts first) |
| `--krita` | `false` | Include Krita AI Diffusion CSVs when exporting `legacy-csv` or `all` |
| `--json-summary` | `false` | Print exported file paths and row counts as JSON |

#### Examples
```bash
# Export a 50,000-row autocomplete CSV keeping tags with at least 25 posts
tagproc export budgeted-csv --max-rows 50000 --min-posts 25

# Export separate per-category CSVs into a custom base output folder
tagproc export split-csv --min-posts 100 --output-dir D:/booru_data

# Regenerate site CSVs + Krita CSVs from an older snapshot into ./my_csvs
tagproc export legacy-csv --snapshot output/snapshots/snapshot_2026-12-04.sqlite --out ./my_csvs --krita

# Run all export targets (split, budgeted, legacy, wildcards) and print JSON summary
tagproc export all --krita --json-summary
```

[↑ Back to top](#table-of-contents)

---

## 4. Exporting Wildcards

Running `tagproc export wildcards` without `--filter` or `--spec` exports full `artists`, `copyrights`, `characters`, `characters_by_series.yaml`, `species`, and `species_tree.yaml` packs.

Use `--filter` (`-F`) with `<type>:<value>` to export targeted subsets. You can repeat `-F` or pass comma-separated values.

### Filter Types
| Filter | Needs Implications | Needs Tag Groups | Description |
| :--- | :---: | :---: | :--- |
| `series:<name>` | ✅ | ❌ | Characters linked to one or more copyright series (`danbooru`/`e621`) |
| `group:<name>` | ❌ | ✅ | Curated wiki `tag_groups` (`danbooru`/`e621`). `.txt` is flat; `.yaml` keeps wiki sub-headings. |
| `species:<clade>` | ✅ | ❌ | Species implying a parent clade (`e621` only) |
| `root:<tag>` | ✅ | ❌ | Every tag that directly or transitively implies `<tag>` (`danbooru`/`e621`) |
| `pattern:<glob>` | ❌ | ❌ | Glob match (`*`, `?`) across **all 6 sites**. Quote patterns containing `*`. |
| `category:<name>` | ❌ | ❌ | All tags in one category (`general`, `artist`, `copyright`, `character`, `species`, `meta`, `lore`) |

Curated `group:` names are listed on the provider wikis:
* **Danbooru:** <https://danbooru.donmai.us/wiki_pages/tag_groups>
* **e621:** <https://e621.net/wiki_pages/1671>

### Wildcard Flags
| Flag | Default | Description |
| :--- | :--- | :--- |
| `-F` / `--filter` | *(none)* | Repeatable filter (`series:`, `species:`, `group:`, `root:`, `pattern:`, `category:`) |
| `--format` | `both` | Output file format: `txt`, `yaml`, or `both` |
| `--top-n` | *(none)* | Cap each exported list/section at the top `N` tags by post count |
| `-s` / `--source` | *(all)* | Restrict tags, implications, and `tag_groups` to one provider (`danbooru`, `e621`, etc.) |
| `--spec` | *(none)* | Path to a YAML file defining custom packs with `exclude` rules (Section 5) |
| `--only` | *(all)* | Comma-separated pack names to export from `--spec` |

#### Examples
```bash
# Export characters from Touhou and Blue Archive
tagproc export wildcards --filter series:touhou,blue_archive

# Export curated hair styles and attire wiki tag groups
tagproc export wildcards --filter group:hair_styles --filter group:attire

# Export e621 canine and feline species as YAML only
tagproc export wildcards --filter species:canine,feline --source e621 --format yaml

# Export top 100 tags implying 'dress' or 'wings' as flat TXT files
tagproc export wildcards --filter root:dress --filter root:wings --format txt --top-n 100

# Export tags ending in _hair or _eyes with at least 200 posts
tagproc export wildcards --filter "pattern:*_hair,*_eyes" --min-posts 200

# Export top 1,000 artist tags directly into a ComfyUI wildcards folder
tagproc export wildcards --filter category:artist --top-n 1000 --out C:/ComfyUI/wildcards
```

[↑ Back to top](#table-of-contents)

---

## 5. Reusable Wildcard Packs

Use a YAML file when you need to **exclude unwanted tags** or save presets to re-run after future scrapes.

### Step 1: Create a YAML Spec File
Each top-level key becomes the output filename (`hair_colors` writes `hair_colors.txt` and `hair_colors.yaml`):

```yaml
hair_colors:
  patterns: ["*_hair"]
  exclude: ["long_hair", "short_hair", "medium_hair", "pubic_hair", "*_hair_ornament"]
  min_posts: 100
  top_n: 50
```

### Step 2: Export Your Packs
```bash
# Export every pack defined in wildcards.yaml
tagproc export wildcards --spec wildcards.yaml
```

### Multiple Packs & Selective Export
```yaml
hair_colors:
  patterns: ["*_hair"]
  exclude: ["long_hair", "short_hair", "pubic_hair"]

touhou_chars:
  series: [touhou]
  top_n: 100

attire_curated:
  tag_groups: [attire]
```

```bash
# Export every pack defined in wildcards.yaml
tagproc export wildcards --spec wildcards.yaml

# Export only touhou_chars and attire_curated from wildcards.yaml
tagproc export wildcards --spec wildcards.yaml --only touhou_chars,attire_curated
```

**Supported YAML pack keys:**
`series`, `species`, `tag_groups` (or `groups`), `roots`, `patterns`, `category`, `exclude`, `min_posts`, `top_n`.

[↑ Back to top](#table-of-contents)

---

## 6. Searching Your Snapshot

| Flag | Default | Description |
| :--- | :--- | :--- |
| `-d` / `--snapshot` | `snapshot_latest.sqlite` | SQLite snapshot to search using FTS5 prefix matching |
| `-f` / `--file` | *(none)* | Fallback CSV file to search when no snapshot exists |
| `-s` / `--source` | *(all)* | Filter results to one provider (`danbooru`, `e621`, etc.) |
| `-c` / `--category` | *(all)* | Filter results to one canonical category |
| `-n` / `--limit` | `20` | Maximum number of results (sorted by post count descending) |
| `-o` / `--output-dir` | `output/` | Base output folder used to locate the latest snapshot or CSV |
| `--json-summary` | `false` | Print matching rows as JSON |

#### Examples
```bash
# Find exact copyright tag names matching "genshin"
tagproc search "genshin" --category copyright

# Search up to 10 e621 species tags matching "wolf"
tagproc search "wolf" --source e621 --category species --limit 10

# Search a standalone CSV file instead of a snapshot
tagproc search "ponytail" --file output/tag_lists/danbooru_2026-12-04.csv

# Search a specific snapshot and output results as JSON
tagproc search "blue_eyes" --snapshot output/snapshots/snapshot_2026-12-04.sqlite --json-summary
```

[↑ Back to top](#table-of-contents)

---

## 7. Interactive Console & Global Flags

* `tagproc`: Launches the `tagproc>` interactive console with Tab autocomplete.
  * Console-only commands: `help`, `clear`, `exit` (`quit`, `q`).
  * Supports `wizard`, `run`, `export`, and `search` with the same CLI flags.
* `tagproc --wizard`: Launches the guided setup wizard directly.
* `tagproc -v` / `--verbose`: Enables debug logging.

[↑ Back to top](#table-of-contents)

---

## 8. Config Profiles & Environment Variables

### Config Profiles
Save repeatable build settings in a `.toml` file (see `.github/ci_default.toml`):

```toml
[build]
sites = "danbooru,e621"
merge_mode = "sum"
min_posts = 25
aliases = true
implications = true
tag_groups = true
krita = false
snapshot = true
```

```bash
# Run a build using settings from my_profile.toml
tagproc run --config my_profile.toml
```

### Environment Variables
Copy `.env.example` to `.env` in the project root (or let `wizard` save it automatically):

| Variable | Purpose |
| :--- | :--- |
| `DANBOORU_USER_ID` | Optional numeric user ID included in Danbooru API `User-Agent` header |
| `GELBOORU_API_KEY`, `GELBOORU_USER_ID` | Required Gelbooru DAPI credentials (from Gelbooru Account Options) |
| `RULE34_API_KEY`, `RULE34_USER_ID` | Required Rule34 DAPI credentials (from Rule34 Account Options) |

[↑ Back to top](#table-of-contents)
