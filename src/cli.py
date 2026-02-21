from __future__ import annotations

import argparse

from src.pipeline.runner import (
    run_all,
    run_build_features,
    run_extract_opcode,
    run_parse_ast,
    run_prepare_dataset,
    run_simplify_astsm,
    run_train_word2vec,
)
from src.utils import load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EDRN preprocessing pipeline")
    parser.add_argument("command", choices=[
        "prepare-dataset",
        "parse-ast",
        "simplify-astsm",
        "extract-opcode",
        "train-word2vec",
        "build-features",
        "run-all",
    ])
    parser.add_argument("--config", default="configs/pipeline.yaml")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    cfg = load_config(args.config)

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
