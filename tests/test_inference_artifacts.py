from pathlib import Path

import src.inference.service as service_module
from src.inference.service import EDRNInferenceService


def _make_service(tmp_path: Path) -> EDRNInferenceService:
    service = object.__new__(EDRNInferenceService)
    service.cfg = {
        "opcode": {
            "mode": "paper_vld_astsm",
            "php_bin": "php",
            "vld_flags": ["-dvld.active=1", "-dvld.execute=0", "-f"],
        }
    }
    service.project_root = tmp_path
    service.analysis_dir = tmp_path / "analysis"
    service.analysis_dir.mkdir(parents=True, exist_ok=True)
    return service


def test_extract_opcodes_paper_vld_astsm_uses_rewritten_php_artifact(tmp_path: Path, monkeypatch):
    service = _make_service(tmp_path)
    php_path = tmp_path / "sample.php"
    php_path.write_text("<?php echo 1;", encoding="utf-8")
    rewritten_php = service.analysis_dir / "sample.astsm.rewritten.php"
    rewritten_php.write_text("<?php echo 2;", encoding="utf-8")

    service._command_available = lambda command: True
    service._ensure_rewritten_php = lambda path: (rewritten_php, {"q_size": 1, "r_size": 1, "z_size": 0})

    def fake_extract(target: Path, php_bin: str, vld_flags: list[str]):
        assert target == rewritten_php
        return ["ASSIGN", "RETURN"]

    monkeypatch.setattr(service_module, "_extract_with_vld", fake_extract)

    opcodes, mode, used_astsm = EDRNInferenceService._extract_opcodes(service, php_path, pipeline_mode="paper_vld_astsm")
    assert opcodes == ["ASSIGN", "RETURN"]
    assert mode == "paper_vld_astsm"
    assert used_astsm is True


def test_extract_opcodes_paper_astsm_prefers_rewritten_ast_artifact(tmp_path: Path, monkeypatch):
    service = _make_service(tmp_path)
    php_path = tmp_path / "sample.php"
    php_path.write_text("<?php echo 1;", encoding="utf-8")

    raw_ast = {"nodeType": "Stmt_List", "stmts": [{"nodeType": "Expr_Assign"}]}
    rewritten_ast = {"nodeType": "Stmt_List", "stmts": [{"nodeType": "Expr_FuncCall"}]}

    service._parse_ast = lambda path: raw_ast
    service._load_astsm_artifact = lambda path: (rewritten_ast, tmp_path / "rewritten.php", {"q_size": 0, "r_size": 0, "z_size": 0})

    def fail_python_astsm(*args, **kwargs):
        raise AssertionError("Python ASTSM fallback should not be used when rewritten AST artifact exists")

    def fake_extract(astsm_path: Path):
        payload = astsm_path.read_text(encoding="utf-8")
        assert "Expr_FuncCall" in payload
        return ["DO_FCALL"]

    monkeypatch.setattr(service_module, "ASTSM", fail_python_astsm)
    monkeypatch.setattr(service_module, "_extract_mock_from_astsm", fake_extract)

    opcodes, mode, used_astsm = EDRNInferenceService._extract_opcodes(service, php_path, pipeline_mode="paper_astsm")
    assert opcodes == ["DO_FCALL"]
    assert mode == "paper_astsm_tokens"
    assert used_astsm is True


def test_load_ast_views_prefers_rewritten_ast_artifact(tmp_path: Path, monkeypatch):
    service = _make_service(tmp_path)
    php_path = tmp_path / "sample.php"
    php_path.write_text("<?php echo 1;", encoding="utf-8")

    raw_ast = {"nodeType": "Stmt_List", "stmts": [{"nodeType": "Expr_Assign"}]}
    rewritten_ast = {"nodeType": "Stmt_List", "stmts": [{"nodeType": "Expr_FuncCall"}]}

    service._parse_ast = lambda path: raw_ast
    service._load_astsm_artifact = lambda path: (rewritten_ast, tmp_path / "rewritten.php", {"q_size": 0, "r_size": 0, "z_size": 0})
    service._summarize_ast_node = lambda node, **kwargs: {"label": str(node["stmts"][0]["nodeType"]), "children": []}

    def fail_python_astsm(*args, **kwargs):
        raise AssertionError("Python ASTSM fallback should not be used when rewritten AST artifact exists")

    monkeypatch.setattr(service_module, "ASTSM", fail_python_astsm)

    ast_tree, astsm_tree = EDRNInferenceService._load_ast_views(service, php_path, use_astsm=True)
    assert ast_tree["label"] == "Expr_Assign"
    assert astsm_tree["label"] == "Expr_FuncCall"


def test_inference_command_available_accepts_wsl_php(tmp_path: Path, monkeypatch):
    service = _make_service(tmp_path)
    monkeypatch.setattr(service_module, "php_command_available", lambda command: True)
    assert EDRNInferenceService._command_available(service, r"C:\missing\php.exe") is True
