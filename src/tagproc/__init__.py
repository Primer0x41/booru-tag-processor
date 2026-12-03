"""Universal Booru Tag List Processor package."""

import os
from pathlib import Path


def project_root() -> Path:
    """Resolve the repository root (contains blacklist.json or cwd fallback)."""
    here = Path(__file__).resolve()
    for parent in (here.parent.parent.parent, Path.cwd()):
        if (parent / "blacklist.json").exists():
            return parent
    return Path.cwd()


def _load_dotenv(path: Path | None = None) -> None:
    """Load KEY=VALUE pairs from .env into os.environ without overwriting existing vars."""
    env_file = path or (project_root() / ".env")
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip("\"'"))


def save_dotenv_vars(updates: dict[str, str], path: Path | None = None) -> None:
    """Persist KEY=VALUE pairs to .env and update os.environ."""
    if not updates:
        return
    env_file = path or (project_root() / ".env")
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.is_file() else []
    remaining = dict(updates)
    new_lines: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                new_lines.append(f"{k}={remaining.pop(k)}")
                continue
        new_lines.append(raw)
    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")
    env_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.environ.update(updates)


_load_dotenv()
