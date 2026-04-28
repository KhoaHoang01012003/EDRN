from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.astsm.simplifier import ASTSM_batch
from src.metadata import read_samples_csv, write_samples_csv
from src.utils import load_config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run ASTSM batch in small chunks and append progress to a markdown log.")
    parser.add_argument("--config", type=Path, default=Path("configs/pipeline.yaml"))
    parser.add_argument("--chunk-size", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on eligible samples, useful for smoke runs.")
    parser.add_argument("--log-md", type=Path, default=Path("metadata/astsm_run_log.md"))
    parser.add_argument("--only-missing", action="store_true", help="Only process rows that still miss ASTSM artifacts.")
    return parser.parse_args()


def _append_markdown(log_path: Path, lines: list[str]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if log_path.exists() else "w"
    with log_path.open(mode, encoding="utf-8") as fh:
        if mode == "w":
            fh.write("# ASTSM Run Log\n\n")
        fh.write("\n".join(lines).rstrip() + "\n\n")


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _acquire_run_lock(pid_file: Path) -> None:
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    if pid_file.exists():
        try:
            existing_pid = int(pid_file.read_text(encoding="utf-8").strip())
        except ValueError:
            existing_pid = 0
        if _pid_alive(existing_pid):
            raise SystemExit(
                f"ASTSM batch already running with pid={existing_pid}. "
                f"Stop that process or delete stale lock {pid_file} first."
            )
    pid_file.write_text(str(os.getpid()), encoding="utf-8")


def _release_run_lock(pid_file: Path) -> None:
    try:
        if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
            pid_file.unlink()
    except OSError:
        pass


def _row_key(row: dict[str, str]) -> str:
    return str(row.get("sample_id", "")).strip()


def _merge_rows(original: list[dict[str, str]], updates: list[dict[str, str]]) -> list[dict[str, str]]:
    update_map = {_row_key(row): row for row in updates if _row_key(row)}
    merged: list[dict[str, str]] = []
    for row in original:
        key = _row_key(row)
        merged.append(update_map.get(key, row))
    return merged


def _eligible_rows(rows: list[dict[str, str]], only_missing: bool) -> list[dict[str, str]]:
    eligible = [row for row in rows if row.get("path_ast")]
    if only_missing:
        eligible = [row for row in eligible if not row.get("path_astsm") or not row.get("path_rewritten_php")]
    return eligible


def main() -> None:
    args = parse_args()
    cfg = load_config(args.config)
    project_root = Path(cfg["project_root"]).resolve()
    pid_file = project_root / ".tmp_runtime" / "astsm_batch.pid"
    _acquire_run_lock(pid_file)
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    try:
        rows = read_samples_csv(metadata_path)
        eligible = _eligible_rows(rows, args.only_missing)
        if args.limit > 0:
            eligible = eligible[: args.limit]

        row_map = {_row_key(row): row for row in rows if _row_key(row)}
        total = len(eligible)
        started_at = datetime.now(timezone.utc).isoformat()
        _append_markdown(
            project_root / args.log_md,
            [
                f"## Run {started_at}",
                f"- config: `{args.config}`",
                f"- total_rows: `{len(rows)}`",
                f"- eligible_rows: `{total}`",
                f"- chunk_size: `{args.chunk_size}`",
                f"- only_missing: `{args.only_missing}`",
                f"- pid_file: `{pid_file}`",
            ],
        )

        for offset in range(0, total, args.chunk_size):
            chunk = eligible[offset : offset + args.chunk_size]
            chunk_started = datetime.now(timezone.utc).isoformat()
            updated = ASTSM_batch(cfg, chunk)
            for row in updated:
                key = _row_key(row)
                if key:
                    row_map[key] = row
            merged = [row_map[_row_key(row)] for row in rows if _row_key(row)]
            merged = _merge_rows(rows, merged)
            write_samples_csv(metadata_path, merged)

            succeeded = sum(1 for row in updated if row.get("path_astsm") and row.get("path_rewritten_php"))
            failed = len(updated) - succeeded
            chunk_errors_path = project_root / cfg["paths"].get("astsm_error_log", "metadata/astsm_errors.log")
            error_lines = chunk_errors_path.read_text(encoding="utf-8").splitlines() if chunk_errors_path.exists() else []
            summary = [
                f"- chunk: `{offset // args.chunk_size + 1}`",
                f"- started_at: `{chunk_started}`",
                f"- processed: `{len(updated)}`",
                f"- succeeded: `{succeeded}`",
                f"- failed: `{failed}`",
                f"- astsm_error_log_lines: `{len(error_lines)}`",
            ]
            if failed:
                sample_ids = [row.get("sample_id", "") for row in updated if not row.get("path_astsm")]
                summary.append(f"- failed_samples: `{', '.join(sample_ids[:10])}`")
            _append_markdown(project_root / args.log_md, summary)

        finished_at = datetime.now(timezone.utc).isoformat()
        _append_markdown(
            project_root / args.log_md,
            [
                f"## Finished {finished_at}",
                f"- processed_rows: `{total}`",
                f"- metadata_path: `{metadata_path}`",
            ],
        )
    finally:
        _release_run_lock(pid_file)


if __name__ == "__main__":
    main()
