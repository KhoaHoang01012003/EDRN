#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

CONFIG_PATH="${1:-configs/pipeline.yaml}"

if [[ -x ".venv/bin/python" ]]; then
  PYTHON_BIN=".venv/bin/python"
else
  PYTHON_BIN="python3"
fi

"$PYTHON_BIN" -m src.cli prepare-dataset --config "$CONFIG_PATH"
"$PYTHON_BIN" -m src.cli parse-ast --config "$CONFIG_PATH"
"$PYTHON_BIN" -m src.cli simplify-astsm --config "$CONFIG_PATH"
"$PYTHON_BIN" -m src.cli extract-opcode --config "$CONFIG_PATH"
"$PYTHON_BIN" -m src.cli train-word2vec --config "$CONFIG_PATH"
"$PYTHON_BIN" -m src.cli build-features --config "$CONFIG_PATH"

echo "Pipeline finished"
