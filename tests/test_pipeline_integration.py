from pathlib import Path

import numpy as np

from src.pipeline.runner import (
    run_build_features,
    run_extract_opcode,
    run_parse_ast,
    run_simplify_astsm,
    run_train_word2vec,
)
from src.metadata import write_samples_csv


def test_pipeline_to_word2vec_with_mock_modes(tmp_path: Path):
    (tmp_path / "data/raw/malicious").mkdir(parents=True)
    (tmp_path / "data/raw/benign").mkdir(parents=True)
    (tmp_path / "metadata").mkdir(parents=True)

    mal = tmp_path / "data/raw/malicious/m1.php"
    ben = tmp_path / "data/raw/benign/b1.php"
    mal.write_text("<?php $a='ab'; $b=$a; $c=$b.'z';", encoding="utf-8")
    ben.write_text("<?php $x=1; $y=$x+2;", encoding="utf-8")

    rows = [
        {
            "sample_id": "m1",
            "label": "1",
            "source": "test",
            "path_raw": "data/raw/malicious/m1.php",
            "path_ast": "",
            "path_astsm": "",
            "path_opcode": "",
        },
        {
            "sample_id": "b1",
            "label": "0",
            "source": "test",
            "path_raw": "data/raw/benign/b1.php",
            "path_ast": "",
            "path_astsm": "",
            "path_opcode": "",
        },
    ]
    write_samples_csv(tmp_path / "metadata/samples.csv", rows)

    cfg = {
        "project_root": str(tmp_path),
        "paths": {
            "raw_data": "data/raw",
            "repos_cache": "data/repos_cache",
            "ast_dir": "data/interim/ast",
            "astsm_dir": "data/interim/ast_simplified",
            "opcode_dir": "data/interim/opcodes",
            "processed_dir": "data/processed",
            "metadata_csv": "metadata/samples.csv",
            "opcode_vocab": "metadata/opcode_vocab.json",
            "parse_error_log": "metadata/parse_errors.log",
        },
        "php_parser": {"mode": "mock", "php_bin": "php", "script_path": "scripts/php/ast_dump.php"},
        "opcode": {"mode": "mock_astsm", "php_bin": "php", "vld_flags": ["-dvld.active=1", "-dvld.execute=0", "-f"]},
        "word2vec": {"vector_size": 100, "window": 3, "min_count": 1, "sg": 1, "epochs": 5, "workers": 1, "seed": 7},
        "features": {"max_len": 32},
    }

    run_parse_ast(cfg)
    run_simplify_astsm(cfg)
    run_extract_opcode(cfg)
    run_train_word2vec(cfg)
    run_build_features(cfg)

    npz = np.load(tmp_path / "data/processed/sequences_w2v.npz", allow_pickle=True)
    assert npz["X"].shape == (2, 32, 100)
    assert npz["y"].shape == (2,)
    assert set(npz["sample_ids"].tolist()) == {"m1", "b1"}
