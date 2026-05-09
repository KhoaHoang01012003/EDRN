from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.opcode.table import (
    build_top_opcode_rows,
    collect_opcode_counters_from_metadata,
    collect_opcode_counters_from_scan_results,
    format_markdown_table,
    write_opcode_table_csv,
    write_opcode_table_json,
)
from src.utils import load_config


def _run_stage(command: str, cfg: dict) -> None:
    from src.pipeline.runner import (
        run_extract_opcode,
        run_parse_ast,
        run_prepare_dataset,
        run_simplify_astsm,
    )

    dispatch = {
        "prepare-dataset": run_prepare_dataset,
        "parse-ast": run_parse_ast,
        "simplify-astsm": run_simplify_astsm,
        "extract-opcode": run_extract_opcode,
    }
    print(f"[check-opcode-table] run: {command}", flush=True)
    dispatch[command](cfg)


def _has_metadata_opcodes(cfg: dict) -> bool:
    project_root = Path(cfg["project_root"]).resolve()
    metadata_path = project_root / cfg["paths"]["metadata_csv"]
    if not metadata_path.exists():
        return False
    counters, sample_counts = collect_opcode_counters_from_metadata(cfg)
    return any(sample_counts.values()) and any(counter for counter in counters.values())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build the paper-style top opcode table for normal vs malicious PHP samples."
    )
    parser.add_argument("--config", default="configs/pipeline.yaml", help="Pipeline config path.")
    parser.add_argument("--top-n", type=int, default=10, help="Number of rankings to print.")
    parser.add_argument("--run-pipeline", action="store_true", help="Run prepare/parse/ASTSM/opcode stages before checking.")
    parser.add_argument("--clone-sources", action="store_true", help="Clone DEFAULT_SOURCES into data/raw before extracting opcodes.")
    parser.add_argument("--demo-fallback", default="", help="Optional demo_report/scan_results.json fallback when dataset opcodes are absent.")
    parser.add_argument("--no-counts", action="store_true", help="Print only opcode names, without frequencies.")
    parser.add_argument("--out-csv", default="metadata/opcode_top_table.csv", help="CSV output path. Use empty string to skip.")
    parser.add_argument("--out-json", default="metadata/opcode_top_table.json", help="JSON output path. Use empty string to skip.")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    config_path = Path(args.config)
    cfg = load_config(config_path)
    project_root = Path(cfg["project_root"]).resolve()

    if args.clone_sources:
        cfg.setdefault("dataset", {})["mode"] = "sources"

    if args.run_pipeline:
        _run_stage("prepare-dataset", cfg)
        _run_stage("parse-ast", cfg)
        if cfg.get("astsm", {}).get("enabled", True):
            _run_stage("simplify-astsm", cfg)
        _run_stage("extract-opcode", cfg)

    source = "metadata opcode files"
    counters, sample_counts = collect_opcode_counters_from_metadata(cfg)

    if not any(sample_counts.values()):
        fallback_path = Path(args.demo_fallback)
        if not fallback_path.is_absolute():
            fallback_path = project_root / fallback_path
        if not args.demo_fallback or not fallback_path.exists():
            metadata_path = project_root / cfg["paths"]["metadata_csv"]
            raw_root = project_root / cfg["paths"].get("raw_data", "data/raw")
            raise SystemExit(
                "No dataset opcode data found.\n"
                f"Checked metadata: {metadata_path}\n"
                f"Checked raw dataset root: {raw_root}\n"
                "Use one of these commands:\n"
                "  python scripts/check_opcode_table.py --run-pipeline --clone-sources\n"
                "  python scripts/check_opcode_table.py --run-pipeline   # if data/raw already exists\n"
                "  python scripts/check_opcode_table.py --demo-fallback demo_report/scan_results.json"
            )
        source = str(fallback_path)
        counters, sample_counts = collect_opcode_counters_from_scan_results(fallback_path)

    rows = build_top_opcode_rows(counters, top_n=max(1, args.top_n))
    print(f"[check-opcode-table] source={source}")
    print(f"[check-opcode-table] normal_samples={sample_counts['normal']} malicious_samples={sample_counts['malicious']}")
    print(format_markdown_table(rows, include_counts=not args.no_counts))

    if args.out_csv:
        out_csv = Path(args.out_csv)
        if not out_csv.is_absolute():
            out_csv = project_root / out_csv
        write_opcode_table_csv(out_csv, rows)
        print(f"[check-opcode-table] csv={out_csv}")

    if args.out_json:
        out_json = Path(args.out_json)
        if not out_json.is_absolute():
            out_json = project_root / out_json
        write_opcode_table_json(out_json, rows, sample_counts)
        print(f"[check-opcode-table] json={out_json}")


if __name__ == "__main__":
    main()
