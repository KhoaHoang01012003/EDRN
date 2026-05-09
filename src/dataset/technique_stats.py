from __future__ import annotations

import csv
import json
import re
from collections import OrderedDict
from pathlib import Path
from typing import Iterable

from src.metadata import read_samples_csv


TECHNIQUE_GROUPS: "OrderedDict[str, list[str]]" = OrderedDict(
    [
        ("Encoding/Decoding", ["base64_decode", "base64_encode", "urldecode", "urlencode"]),
        ("String transformation", ["strrev", "str_rot13", "str_replace", "substr", "chr", "ord"]),
        ("Compression/Decompression", ["gzinflate", "gzdeflate", "gzcompress", "gzuncompress"]),
        ("Dynamic execution", ["eval", "assert", "preg_replace", "create_function"]),
        ("Command execution", ["system", "exec", "shell_exec", "passthru", "popen", "proc_open"]),
        ("External input", ["$_GET", "$_POST", "$_REQUEST", "$_COOKIE", "$_SERVER"]),
        ("File operation", ["fopen", "fwrite", "file_put_contents", "unlink", "move_uploaded_file"]),
    ]
)


def _indicator_pattern(indicator: str) -> re.Pattern[str]:
    if indicator.startswith("$_"):
        return re.compile(rf"(?<![\w$]){re.escape(indicator)}\b", re.IGNORECASE)
    return re.compile(rf"(?<![\w$\\]){re.escape(indicator)}\s*\(", re.IGNORECASE)


COMPILED_GROUPS = {
    group: [(indicator, _indicator_pattern(indicator)) for indicator in indicators]
    for group, indicators in TECHNIQUE_GROUPS.items()
}


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_sample_path(project_root: Path, row: dict[str, str]) -> Path | None:
    candidates: list[Path] = []
    for key in ("path_raw", "path_rewritten_php"):
        value = str(row.get(key, "")).strip()
        if value:
            candidates.append(project_root / value)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0] if candidates else None


def _load_checkpoint_sample_ids(ckpt_path: Path, split: str) -> set[str]:
    import torch

    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    sample_ids = [str(sample_id) for sample_id in ckpt.get("sample_ids", [])]
    if not sample_ids:
        raise RuntimeError(f"Checkpoint has no sample_ids: {ckpt_path}")

    if split == "all":
        selected_indices = list(range(len(sample_ids)))
    else:
        key = f"{split}_indices"
        selected_indices = [int(idx) for idx in ckpt.get(key, [])]
        if not selected_indices:
            raise RuntimeError(f"Checkpoint has no {key}: {ckpt_path}")

    return {
        sample_ids[idx]
        for idx in selected_indices
        if 0 <= idx < len(sample_ids)
    }


def _filter_rows(
    rows: Iterable[dict[str, str]],
    selected_sample_ids: set[str] | None,
    label_filter: str = "all",
) -> list[dict[str, str]]:
    label_map = {
        "all": None,
        "malicious": "1",
        "attack": "1",
        "benign": "0",
    }
    wanted_label = label_map[label_filter]
    filtered = []
    for row in rows:
        if selected_sample_ids is not None and str(row.get("sample_id", "")) not in selected_sample_ids:
            continue
        if wanted_label is not None and str(row.get("label", "")).strip() != wanted_label:
            continue
        filtered.append(row)
    return filtered


def scan_php_techniques(text: str) -> dict[str, list[str]]:
    matches: dict[str, list[str]] = {}
    for group, indicators in COMPILED_GROUPS.items():
        found = [indicator for indicator, pattern in indicators if pattern.search(text)]
        if found:
            matches[group] = found
    return matches


def summarize_technique_rows(rows: list[dict[str, str]], project_root: Path) -> tuple[list[dict[str, object]], dict[str, int]]:
    total = len(rows)
    summary = {
        group: {
            "technique_group": group,
            "indicators": ", ".join(TECHNIQUE_GROUPS[group]),
            "samples": 0,
            "malicious_samples": 0,
            "benign_samples": 0,
            "percent": 0.0,
        }
        for group in TECHNIQUE_GROUPS
    }
    skipped = {
        "missing_path": 0,
        "missing_file": 0,
        "read_error": 0,
    }

    for row in rows:
        sample_path = _resolve_sample_path(project_root, row)
        if sample_path is None:
            skipped["missing_path"] += 1
            continue
        if not sample_path.exists():
            skipped["missing_file"] += 1
            continue
        try:
            text = sample_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            skipped["read_error"] += 1
            continue

        label = str(row.get("label", "")).strip()
        matches = scan_php_techniques(text)
        for group in matches:
            summary[group]["samples"] += 1
            if label == "1":
                summary[group]["malicious_samples"] += 1
            elif label == "0":
                summary[group]["benign_samples"] += 1

    for item in summary.values():
        item["percent"] = round((int(item["samples"]) / total * 100.0), 4) if total else 0.0

    return list(summary.values()), skipped


def write_technique_summary_csv(path: Path, rows: list[dict[str, object]]) -> None:
    _ensure_dir(path.parent)
    fieldnames = [
        "technique_group",
        "indicators",
        "samples",
        "malicious_samples",
        "benign_samples",
        "percent",
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run_technique_stats(
    cfg: dict,
    *,
    ckpt: Path | None = None,
    split: str = "all",
    label_filter: str = "all",
    out_csv: Path | None = None,
    out_json: Path | None = None,
) -> dict[str, object]:
    project_root = Path(cfg["project_root"]).resolve()
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    rows = read_samples_csv(metadata_path)

    if ckpt is not None and not ckpt.is_absolute():
        ckpt = project_root / ckpt
    selected_sample_ids = _load_checkpoint_sample_ids(ckpt, split) if ckpt is not None else None
    rows = _filter_rows(rows, selected_sample_ids, label_filter=label_filter)

    summary_rows, skipped = summarize_technique_rows(rows, project_root)

    stats_dir = _ensure_dir(project_root / "metadata")
    csv_path = out_csv or stats_dir / f"technique_stats_{split}.csv"
    json_path = out_json or stats_dir / f"technique_stats_{split}.json"
    if not csv_path.is_absolute():
        csv_path = project_root / csv_path
    if not json_path.is_absolute():
        json_path = project_root / json_path

    write_technique_summary_csv(csv_path, summary_rows)
    payload = {
        "metadata_csv": str(metadata_path),
        "checkpoint": str(ckpt) if ckpt is not None else "",
        "split": split,
        "label_filter": label_filter,
        "total_samples": len(rows),
        "skipped": skipped,
        "summary": summary_rows,
    }
    _ensure_dir(json_path.parent)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[technique-stats] split={split} label_filter={label_filter} total_samples={len(rows)}")
    for row in summary_rows:
        print(
            "[technique-stats] "
            f"{row['technique_group']}: samples={row['samples']} "
            f"malicious={row['malicious_samples']} benign={row['benign_samples']} "
            f"percent={row['percent']}%"
        )
    print(
        "[technique-stats] "
        f"skipped_missing_path={skipped['missing_path']} "
        f"skipped_missing_file={skipped['missing_file']} "
        f"skipped_read_error={skipped['read_error']}"
    )
    print(f"[technique-stats] saved_csv={csv_path}")
    print(f"[technique-stats] saved_json={json_path}")

    return payload
