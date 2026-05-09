from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Iterable

from src.metadata import read_samples_csv


LABEL_NAMES = {
    "0": "normal",
    "benign": "normal",
    "normal": "normal",
    "allow": "normal",
    "1": "malicious",
    "attack": "malicious",
    "malicious": "malicious",
    "block": "malicious",
}


def _project_path(project_root: Path, value: str) -> Path:
    path = Path(str(value).strip())
    if path.is_absolute():
        return path
    return project_root / path


def _read_opcode_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [token for token in path.read_text(encoding="utf-8", errors="replace").split() if token]


def _normalized_label(value: str) -> str:
    return LABEL_NAMES.get(str(value).strip().lower(), "")


def collect_opcode_counters_from_metadata(cfg: dict) -> tuple[dict[str, Counter[str]], dict[str, int]]:
    project_root = Path(cfg["project_root"]).resolve()
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    rows = read_samples_csv(metadata_path)

    counters: dict[str, Counter[str]] = {"normal": Counter(), "malicious": Counter()}
    sample_counts = {"normal": 0, "malicious": 0}

    for row in rows:
        label = _normalized_label(row.get("label", ""))
        opcode_rel = str(row.get("path_opcode", "")).strip()
        if label not in counters or not opcode_rel:
            continue

        opcodes = _read_opcode_file(_project_path(project_root, opcode_rel))
        if not opcodes:
            continue
        counters[label].update(opcodes)
        sample_counts[label] += 1

    return counters, sample_counts


def collect_opcode_counters_from_scan_results(path: Path) -> tuple[dict[str, Counter[str]], dict[str, int]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    counters: dict[str, Counter[str]] = {"normal": Counter(), "malicious": Counter()}
    sample_counts = {"normal": 0, "malicious": 0}

    for result in payload.get("results", []):
        label = _normalized_label(result.get("verdict", ""))
        opcodes = result.get("opcodes") or []
        if label not in counters or not opcodes:
            continue
        counters[label].update(str(opcode) for opcode in opcodes if str(opcode).strip())
        sample_counts[label] += 1

    return counters, sample_counts


def build_top_opcode_rows(
    counters: dict[str, Counter[str]],
    top_n: int = 10,
) -> list[dict[str, str | int]]:
    normal_top = counters.get("normal", Counter()).most_common(top_n)
    malicious_top = counters.get("malicious", Counter()).most_common(top_n)

    rows: list[dict[str, str | int]] = []
    for index in range(top_n):
        normal_opcode, normal_count = normal_top[index] if index < len(normal_top) else ("", 0)
        malicious_opcode, malicious_count = malicious_top[index] if index < len(malicious_top) else ("", 0)
        rows.append(
            {
                "rank": index + 1,
                "normal_opcode": normal_opcode,
                "normal_count": normal_count,
                "malicious_opcode": malicious_opcode,
                "malicious_count": malicious_count,
            }
        )
    return rows


def format_markdown_table(rows: Iterable[dict[str, str | int]], include_counts: bool = True) -> str:
    lines = [
        "| Frequency rankings | Opcodes of normal samples | Opcodes of malicious webshell samples |",
        "|---:|---|---|",
    ]
    for row in rows:
        normal = str(row["normal_opcode"])
        malicious = str(row["malicious_opcode"])
        if include_counts:
            normal = f"{normal} ({row['normal_count']})" if normal else ""
            malicious = f"{malicious} ({row['malicious_count']})" if malicious else ""
        lines.append(f"| {row['rank']} | {normal} | {malicious} |")
    return "\n".join(lines)


def write_opcode_table_csv(path: Path, rows: Iterable[dict[str, str | int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["rank", "normal_opcode", "normal_count", "malicious_opcode", "malicious_count"]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})


def write_opcode_table_json(path: Path, rows: Iterable[dict[str, str | int]], sample_counts: dict[str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "sample_counts": sample_counts,
        "rows": list(rows),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
