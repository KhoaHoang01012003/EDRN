from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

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
        encoding="utf-8",
        errors="replace",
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


def _label_from_folder(path: Path) -> str:
    parent = path.parent.name.lower()
    if parent == "malicious":
        return "1"
    if parent == "benign":
        return "0"
    raise ValueError(f"Cannot infer label from folder for {path}")


def _source_from_raw_path(path: Path) -> str:
    parts = path.parts
    if len(parts) >= 2:
        return parts[-2]
    return path.parent.name or "unknown"


def _stable_sample_id(path: Path, project_root: Path) -> str:
    rel = relpath(path, project_root).replace("\\", "/")
    digest = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:16]
    stem = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in path.stem)
    return f"{stem}_{digest}"


def _append_row(rows: list[dict[str, str]], project_root: Path, file_path: Path, label_value: str, source_name: str) -> None:
    rows.append(
        {
            "sample_id": _stable_sample_id(file_path, project_root),
            "label": label_value,
            "source": source_name,
            "path_raw": relpath(file_path, project_root),
            "path_ast": "",
            "path_astsm": "",
            "path_rewritten_php": "",
            "path_opcode": "",
        }
    )


def _prepare_from_raw_tree(cfg: dict) -> None:
    project_root = Path(cfg["project_root"]).resolve()
    raw_root = ensure_dir(project_root / cfg["paths"]["raw_data"])
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    clone_error_log = project_root / cfg["paths"].get("clone_error_log", "metadata/clone_errors.log")
    progress_every = int(cfg.get("dataset", {}).get("progress_every", 250))
    dedup_by_hash = bool(cfg.get("dataset", {}).get("dedup_by_hash", False))

    rows: list[dict[str, str]] = []
    seen_hash: set[str] = set()
    php_files = sorted(_iter_php_files(raw_root))
    total = len(php_files)
    print(f"[prepare-dataset] mode=raw_tree total_files={total}", flush=True)

    for idx, file_path in enumerate(php_files, start=1):
        label_value = _label_from_folder(file_path)
        source_name = _source_from_raw_path(file_path)
        file_hash = _sha256(file_path)
        if dedup_by_hash and file_hash in seen_hash:
            continue
        seen_hash.add(file_hash)
        _append_row(rows, project_root, file_path, label_value, source_name)
        if progress_every > 0 and (idx % progress_every == 0 or idx == total):
            print(f"[prepare-dataset] progress={idx}/{total} rows={len(rows)}", flush=True)
            write_samples_csv(metadata_path, rows)

    write_samples_csv(metadata_path, rows)
    clone_error_log.parent.mkdir(parents=True, exist_ok=True)
    clone_error_log.write_text("", encoding="utf-8")
    print(f"[prepare-dataset] done rows={len(rows)} metadata={metadata_path}", flush=True)


def _prepare_from_sources(cfg: dict) -> None:
    project_root = Path(cfg["project_root"]).resolve()
    raw_root = ensure_dir(project_root / cfg["paths"]["raw_data"])
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    repos_root = ensure_dir(project_root / cfg["paths"]["repos_cache"])

    sources = cfg.get("dataset", {}).get("sources") or DEFAULT_SOURCES
    max_files_per_source = int(cfg.get("dataset", {}).get("max_files_per_source", 0))
    strict_sources = bool(cfg.get("dataset", {}).get("strict_sources", False))
    dedup_by_hash = bool(cfg.get("dataset", {}).get("dedup_by_hash", False))
    progress_every = int(cfg.get("dataset", {}).get("progress_every", 250))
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
                if dedup_by_hash and file_hash in seen_hash:
                    continue
                seen_hash.add(file_hash)

                sample_id = f"{label_name}_{src_name}_{file_hash[:16]}"
                out_path = group_target / f"{sample_id}.php"
                shutil.copy2(file_path, out_path)

                rows.append(
                    {
                        "sample_id": sample_id,
                        "label": label_value,
                        "source": src_name,
                        "path_raw": relpath(out_path, project_root),
                        "path_ast": "",
                        "path_astsm": "",
                        "path_rewritten_php": "",
                        "path_opcode": "",
                    }
                )

                copied += 1
                if progress_every > 0 and copied % progress_every == 0:
                    print(f"[prepare-dataset] source={src_name} copied={copied}", flush=True)
                if max_files_per_source > 0 and copied >= max_files_per_source:
                    break

    write_samples_csv(metadata_path, rows)
    clone_error_log.parent.mkdir(parents=True, exist_ok=True)
    clone_error_log.write_text("\n".join(clone_errors), encoding="utf-8")
    print(f"[prepare-dataset] done rows={len(rows)} metadata={metadata_path}", flush=True)


def prepare_dataset(cfg: dict) -> None:
    mode = str(cfg.get("dataset", {}).get("mode", "sources")).strip().lower()
    if mode == "raw_tree":
        return _prepare_from_raw_tree(cfg)
    return _prepare_from_sources(cfg)
