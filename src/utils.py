from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml


def load_config(path: str | Path) -> dict[str, Any]:
    cfg_path = Path(path)
    with cfg_path.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not isinstance(cfg, dict):
        raise ValueError("Config root must be a mapping")
    return cfg


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def relpath(path: Path, base: Path) -> str:
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        return str(path)


def command_available(command: str) -> bool:
    command = str(command).strip()
    if not command:
        return False
    candidate = Path(command)
    if candidate.is_absolute() or "\\" in command or "/" in command:
        return candidate.exists()
    return shutil.which(command) is not None


def _looks_like_php_command(command: str) -> bool:
    normalized = str(command).strip().lower()
    if not normalized:
        return False
    if normalized.startswith("wsl:"):
        return True
    name = Path(normalized).name
    return name in {"php", "php.exe"}


def wsl_php_available() -> bool:
    proc = subprocess.run(
        ["wsl", "bash", "-lc", "command -v php >/dev/null 2>&1"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0


def php_command_available(command: str) -> bool:
    if command_available(command):
        return True
    return _looks_like_php_command(command) and wsl_php_available()


def to_wsl_path(path: str | Path) -> str:
    raw = str(Path(path))
    normalized = raw.replace("\\", "/")
    if len(normalized) >= 3 and normalized[1:3] == ":/":
        drive = normalized[0].lower()
        rest = normalized[2:]
        return f"/mnt/{drive}{rest}"
    return normalized


def build_php_command(php_bin: str, args: list[str | Path], timeout_s: int | float | None = None) -> list[str]:
    php_bin = str(php_bin).strip() or "php"
    if command_available(php_bin):
        return [php_bin, *[str(arg) for arg in args]]

    if not _looks_like_php_command(php_bin) or not wsl_php_available():
        return [php_bin, *[str(arg) for arg in args]]

    parts = ["php"]
    for arg in args:
        if isinstance(arg, Path):
            parts.append(to_wsl_path(arg))
        else:
            parts.append(str(arg))
    if timeout_s is not None:
        try:
            timeout_secs = max(1, int(float(timeout_s)))
        except (TypeError, ValueError):
            timeout_secs = None
        if timeout_secs is not None:
            parts = ["timeout", "-k", "5s", f"{timeout_secs}s", *parts]
    bash_cmd = " ".join(shlex.quote(part) for part in parts)
    return ["wsl", "bash", "-lc", bash_cmd]
