from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

FIELDS = [
    "sample_id",
    "label",
    "source",
    "path_raw",
    "path_ast",
    "path_astsm",
    "path_rewritten_php",
    "path_opcode",
]


def read_samples_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        return [dict(row) for row in reader]


def write_samples_csv(path: Path, rows: Iterable[dict[str, str]]) -> None:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            normalized = {k: row.get(k, "") for k in FIELDS}
            writer.writerow(normalized)
