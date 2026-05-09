from __future__ import annotations

import argparse
from pathlib import Path

from src.dataset.technique_stats import run_technique_stats
from src.utils import load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EDRN preprocessing pipeline")
    parser.add_argument("command", choices=[
        "prepare-dataset",
        "parse-ast",
        "simplify-astsm",
        "extract-opcode",
        "opcode-table",
        "train-word2vec",
        "build-features",
        "technique-stats",
        "run-all",
    ])
    parser.add_argument("--config", default="configs/pipeline.yaml")
    parser.add_argument("--ckpt", default="", help="Optional EDRN checkpoint with sample_ids and train/val/test indices.")
    parser.add_argument("--split", default="all", choices=["all", "train", "val", "test"], help="Dataset split to summarize when --ckpt is provided.")
    parser.add_argument("--label-filter", default="all", choices=["all", "malicious", "attack", "benign"], help="Only summarize samples with this label.")
    parser.add_argument("--out-csv", default="", help="Optional output CSV path for technique statistics.")
    parser.add_argument("--out-json", default="", help="Optional output JSON path for technique statistics.")
    parser.add_argument("--top-n", type=int, default=10, help="Number of opcode rankings to print.")
    parser.add_argument("--scan-results", default="", help="Optional demo_report/scan_results.json fallback for opcode-table.")
    parser.add_argument("--no-counts", action="store_true", help="Print opcode-table without frequency counts.")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    cfg = load_config(args.config)

    if args.command == "technique-stats":
        run_technique_stats(
            cfg,
            ckpt=Path(args.ckpt) if args.ckpt else None,
            split=args.split,
            label_filter=args.label_filter,
            out_csv=Path(args.out_csv) if args.out_csv else None,
            out_json=Path(args.out_json) if args.out_json else None,
        )
    elif args.command == "opcode-table":
        from src.opcode.table import (
            build_top_opcode_rows,
            collect_opcode_counters_from_metadata,
            collect_opcode_counters_from_scan_results,
            format_markdown_table,
            write_opcode_table_csv,
            write_opcode_table_json,
        )

        counters, sample_counts = collect_opcode_counters_from_metadata(cfg)
        if not any(sample_counts.values()) and args.scan_results:
            counters, sample_counts = collect_opcode_counters_from_scan_results(Path(args.scan_results))

        rows = build_top_opcode_rows(counters, top_n=max(1, args.top_n))
        print(f"[opcode-table] normal_samples={sample_counts['normal']} malicious_samples={sample_counts['malicious']}")
        print(format_markdown_table(rows, include_counts=not args.no_counts))
        if args.out_csv:
            write_opcode_table_csv(Path(args.out_csv), rows)
            print(f"[opcode-table] csv={args.out_csv}")
        if args.out_json:
            write_opcode_table_json(Path(args.out_json), rows, sample_counts)
            print(f"[opcode-table] json={args.out_json}")
    else:
        from src.pipeline.runner import (
            run_all,
            run_build_features,
            run_extract_opcode,
            run_parse_ast,
            run_prepare_dataset,
            run_simplify_astsm,
            run_train_word2vec,
        )

        dispatch = {
            "prepare-dataset": run_prepare_dataset,
            "parse-ast": run_parse_ast,
            "simplify-astsm": run_simplify_astsm,
            "extract-opcode": run_extract_opcode,
            "train-word2vec": run_train_word2vec,
            "build-features": run_build_features,
            "run-all": run_all,
        }
        dispatch[args.command](cfg)


if __name__ == "__main__":
    main()
