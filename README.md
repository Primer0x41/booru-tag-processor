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
- **Wildcards ready:** The wizard automatically enables `implications` and `tag_groups` when Danbooru or e621 is selected (and skips them for unsupported sites).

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
  Run `tagproc export wildcards` (or `export wildcards` in the console) to generate `.txt` and `.yaml` packs in `output/wildcards/`, then copy them into your extension's `wildcards/` folder. Use `--filter` (e.g. `--filter series:touhou`, `--filter group:hair_styles`, `--filter "pattern:*_hair"`) or `--spec wildcards.yaml` for targeted packs.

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

## Advanced Usage & Developer Reference

For full CLI flags, wildcard filtering (`--filter`, `--spec`), TOML profiles, search options, and environment variables, see **[ADVANCED_USAGE.md](ADVANCED_USAGE.md)**.