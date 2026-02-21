#!/usr/bin/env bash
set -euo pipefail

CONFIG_PATH="${1:-configs/pipeline.yaml}"

python3 -m src.cli prepare-dataset --config "$CONFIG_PATH"
python3 -m src.cli parse-ast --config "$CONFIG_PATH"
python3 -m src.cli simplify-astsm --config "$CONFIG_PATH"
python3 -m src.cli extract-opcode --config "$CONFIG_PATH"
python3 -m src.cli train-word2vec --config "$CONFIG_PATH"
python3 -m src.cli build-features --config "$CONFIG_PATH"

echo "Pipeline finished"
