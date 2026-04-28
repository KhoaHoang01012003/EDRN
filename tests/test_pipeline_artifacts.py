from pathlib import Path

from src.astsm.simplifier import ASTSM_batch
from src.opcode.extractor import extract_opcode_batch
from src.metadata import write_samples_csv


def test_astsm_batch_php_rewrite_generates_rewritten_php_and_ast(tmp_path: Path, monkeypatch):
    (tmp_path / "data/raw/malicious").mkdir(parents=True)
    (tmp_path / "metadata").mkdir(parents=True)

    raw_php = tmp_path / "data/raw/malicious/sample.php"
    raw_php.write_text("<?php echo 1;", encoding="utf-8")

    rows = [
        {
            "sample_id": "sample",
            "label": "1",
            "source": "test",
            "path_raw": "data/raw/malicious/sample.php",
            "path_ast": "",
            "path_astsm": "",
            "path_rewritten_php": "",
            "path_opcode": "",
        }
    ]
    write_samples_csv(tmp_path / "metadata/samples.csv", rows)

    def fake_rewrite(php_file: Path, php_bin: str, rewrite_script: Path, output_php: Path):
        output_php.parent.mkdir(parents=True, exist_ok=True)
        output_php.write_text("<?php echo 2;", encoding="utf-8")
        return {"output_php": str(output_php)}

    def fake_parse(php_file: Path, parser_script: Path, php_bin: str, mode: str = "php_parser"):
        return {"nodeType": "Stmt_List", "stmts": [{"nodeType": "Stmt_Echo", "exprs": []}]}

    monkeypatch.setattr("src.astsm.simplifier._rewrite_php_with_astsm", fake_rewrite)
    monkeypatch.setattr("src.astsm.simplifier.parse_php_to_ast", fake_parse)

    cfg = {
        "project_root": str(tmp_path),
        "paths": {
            "astsm_dir": "data/interim/ast_simplified",
            "astsm_error_log": "metadata/astsm_errors.log",
        },
        "php_parser": {
            "mode": "php_parser",
            "php_bin": "php",
            "script_path": "scripts/php/ast_dump.php",
        },
        "astsm": {
            "mode": "php_rewrite",
            "rewrite_script": "scripts/php/astsm_rewrite.php",
        },
    }

    updated = ASTSM_batch(cfg, rows)
    row = updated[0]
    assert row["path_rewritten_php"]
    assert row["path_astsm"]
    assert (tmp_path / row["path_rewritten_php"]).exists()
    assert (tmp_path / row["path_astsm"]).exists()


def test_extract_opcode_reuses_existing_rewritten_php(tmp_path: Path, monkeypatch):
    (tmp_path / "data/interim/rewritten_php").mkdir(parents=True)
    (tmp_path / "metadata").mkdir(parents=True)

    rewritten_php = tmp_path / "data/interim/rewritten_php/sample.php"
    rewritten_php.write_text("<?php echo 2;", encoding="utf-8")

    def fake_extract(php_file: Path, php_bin: str, vld_flags: list[str]):
        assert php_file == rewritten_php
        return ["ASSIGN", "RETURN"]

    def fail_rewrite(*args, **kwargs):
        raise AssertionError("rewrite should not be called when path_rewritten_php already exists")

    monkeypatch.setattr("src.opcode.extractor._extract_with_vld", fake_extract)
    monkeypatch.setattr("src.opcode.extractor._rewrite_php_with_astsm", fail_rewrite)

    rows = [
        {
            "sample_id": "sample",
            "label": "1",
            "source": "test",
            "path_raw": "data/raw/malicious/sample.php",
            "path_ast": "",
            "path_astsm": "",
            "path_rewritten_php": "data/interim/rewritten_php/sample.php",
            "path_opcode": "",
        }
    ]

    cfg = {
        "project_root": str(tmp_path),
        "paths": {
            "opcode_dir": "data/interim/opcodes",
            "opcode_error_log": "metadata/opcode_errors.log",
            "opcode_stats": "metadata/opcode_stats.json",
        },
        "opcode": {
            "mode": "paper_vld_astsm",
            "php_bin": "php",
            "vld_flags": ["-dvld.active=1", "-dvld.execute=0", "-f"],
        },
    }

    updated = extract_opcode_batch(cfg, rows)
    row = updated[0]
    assert Path(row["path_rewritten_php"]).as_posix() == "data/interim/rewritten_php/sample.php"
    assert Path(row["path_opcode"]).as_posix() == "data/interim/opcodes/sample.txt"
    assert (tmp_path / row["path_opcode"]).read_text(encoding="utf-8") == "ASSIGN RETURN"

