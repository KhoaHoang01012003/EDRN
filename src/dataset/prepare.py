from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
import os

from src.dataset.sources import DEFAULT_SOURCES
from src.metadata import write_samples_csv
from src.utils import ensure_dir, relpath


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    env = os.environ.copy()
    # Avoid interactive username/password prompts for public repos.
    env["GIT_TERMINAL_PROMPT"] = "0"
    subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        check=True,
        text=True,
        env=env,
    )


def _clone_or_update(repo_url: str, branch: str, target_dir: Path) -> None:
    if (target_dir / ".git").exists():
        _run(["git", "fetch", "--depth", "1", "origin", branch], cwd=target_dir)
        _run(["git", "checkout", branch], cwd=target_dir)
        _run(["git", "pull", "--ff-only", "origin", branch], cwd=target_dir)
        return
    _run(["git", "clone", "--depth", "1", "--branch", branch, repo_url, str(target_dir)])


def _iter_php_files(root: Path):
    for p in root.rglob("*.php"):
        if p.is_file():
            yield p


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def prepare_dataset(cfg: dict) -> None:
    project_root = Path(cfg["project_root"]).resolve()
    raw_root = ensure_dir(project_root / cfg["paths"]["raw_data"])
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    repos_root = ensure_dir(project_root / cfg["paths"]["repos_cache"])

    sources = cfg.get("dataset", {}).get("sources") or DEFAULT_SOURCES
    max_files_per_source = int(cfg.get("dataset", {}).get("max_files_per_source", 0))
    strict_sources = bool(cfg.get("dataset", {}).get("strict_sources", False))
    clone_error_log = project_root / cfg["paths"].get("clone_error_log", "metadata/clone_errors.log")

    rows: list[dict[str, str]] = []
    seen_hash: set[str] = set()
    clone_errors: list[str] = []

    for label_name, label_value in (("malicious", "1"), ("benign", "0")):
        group_sources = sources.get(label_name, [])
        group_target = ensure_dir(raw_root / label_name)

        for source in group_sources:
            src_name = source["name"]
            repo_url = source["url"]
            branch = source.get("branch", "master")
            repo_dir = repos_root / src_name
            try:
                _clone_or_update(repo_url, branch, repo_dir)
            except subprocess.CalledProcessError as exc:
                msg = f"{label_name},{src_name},{repo_url},clone_failed,{exc}"
                clone_errors.append(msg)
                if strict_sources:
                    raise
                continue

            copied = 0
            for file_path in _iter_php_files(repo_dir):
                file_hash = _sha256(file_path)
                if file_hash in seen_hash:
                    continue
                seen_hash.add(file_hash)

                sample_id = f"{label_name}_{src_name}_{file_hash[:16]}"
                out_name = f"{sample_id}.php"
                out_path = group_target / out_name
                shutil.copy2(file_path, out_path)

                rows.append(
                    {
                        "sample_id": sample_id,
                        "label": label_value,
                        "source": src_name,
                        "path_raw": relpath(out_path, project_root),
                        "path_ast": "",
                        "path_astsm": "",
                        "path_opcode": "",
                    }
                )

                copied += 1
                if max_files_per_source > 0 and copied >= max_files_per_source:
                    break

    write_samples_csv(metadata_path, rows)
    clone_error_log.parent.mkdir(parents=True, exist_ok=True)
    clone_error_log.write_text("\n".join(clone_errors), encoding="utf-8")
