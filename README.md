# MalwareAdvance EDRN Preprocessing Pipeline

Pipeline to reproduce the paper's pre-EDRN steps:

1. Parse PHP to AST (nikic/PHP-Parser)
2. Simplify AST (ASTSM)
3. Extract opcodes (VLD)
4. Train Word2Vec (`vector_size=100`)
5. Build sequence features (`.npz`) for downstream EDRN

## CLI

Primary application entrypoints now live in `apps/`.
The root-level `train_edrn.py`, `eval_edrn.py`, `demo_php_predict.py`, and `web_app.py`
are compatibility wrappers so existing commands still work.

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

## Web Upload Gate

Run a small web UI that accepts PHP uploads, scores them with the trained EDRN checkpoint, stores allowed files in an allow directory, and quarantines blocked files.

```bash
python web_app.py --ckpt runs/edrn/best.pt --w2v-model data/processed/word2vec.model --config configs/pipeline.yaml
```

The UI shows:

- block or allow verdict
- benign and malicious probabilities
- extracted opcodes
- top opcode signals that most increased the malicious score
```

## WSL bootstrap

See `scripts/setup_wsl_ubuntu.sh` and `scripts/run_pipeline.sh`.

## Notes

- Default paths follow the agreed layout in `data/` and `metadata/`.
- Tests use mock AST/opcode mode and do not require PHP/VLD.
- Production mode requires PHP CLI + composer dependencies + VLD.
- If the configured Windows `php_bin` is missing but WSL has `php` and `vld`, the parser/ASTSM/opcode stages now fall back to WSL automatically.
- In production, `simplify-astsm` uses `astsm.mode=php_rewrite` to generate both simplified AST JSON and rewritten PHP; `extract-opcode` then reuses `path_rewritten_php` instead of rewriting the sample again.
- See `PAPER_RULE_STATUS.md` for a rule-by-rule alignment status against the paper.
- If a dataset repo is unavailable/private (for example `ysrc/webshell-sample`), the pipeline logs it to `metadata/clone_errors.log` and continues when `dataset.strict_sources=false`.
