# MalwareAdvance EDRN Preprocessing Pipeline

Pipeline to reproduce the paper's pre-EDRN steps:

1. Parse PHP to AST (nikic/PHP-Parser)
2. Simplify AST (ASTSM)
3. Extract opcodes (VLD)
4. Train Word2Vec (`vector_size=100`)
5. Build sequence features (`.npz`) for downstream EDRN

## CLI

```bash
python -m src.cli prepare-dataset --config configs/pipeline.yaml
python -m src.cli parse-ast --config configs/pipeline.yaml
python -m src.cli simplify-astsm --config configs/pipeline.yaml
python -m src.cli extract-opcode --config configs/pipeline.yaml
python -m src.cli train-word2vec --config configs/pipeline.yaml
python -m src.cli build-features --config configs/pipeline.yaml
```

Run all stages:

```bash
python -m src.cli run-all --config configs/pipeline.yaml
```

## WSL bootstrap

See `scripts/setup_wsl_ubuntu.sh` and `scripts/run_pipeline.sh`.

## Notes

- Default paths follow the agreed layout in `data/` and `metadata/`.
- Tests use mock AST/opcode mode and do not require PHP/VLD.
- Production mode requires PHP CLI + composer dependencies + VLD.
- If a dataset repo is unavailable/private (for example `ysrc/webshell-sample`), the pipeline logs it to `metadata/clone_errors.log` and continues when `dataset.strict_sources=false`.
