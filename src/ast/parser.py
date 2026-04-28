from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from src.utils import build_php_command, ensure_dir


class ASTParseError(RuntimeError):
    pass


def _mock_ast_from_php(content: str) -> dict[str, Any]:
    assigns = re.findall(r"\$(\w+)\s*=\s*(['\"][^'\"]*['\"]|\d+|\$\w+)", content)
    stmts = []
    for var, expr in assigns:
        expr_node: dict[str, Any]
        if expr.startswith("$"):
            expr_node = {"nodeType": "Expr_Variable", "name": expr[1:]}
        elif expr.startswith("'") or expr.startswith('"'):
            expr_node = {"nodeType": "Scalar_String", "value": expr[1:-1]}
        else:
            expr_node = {"nodeType": "Scalar_Number", "value": int(expr)}
        stmts.append(
            {
                "nodeType": "Expr_Assign",
                "var": {"nodeType": "Expr_Variable", "name": var},
                "expr": expr_node,
            }
        )
    return {"nodeType": "Stmt_List", "stmts": stmts}


def parse_php_to_ast(
    php_file: Path,
    parser_script: Path,
    php_bin: str,
    mode: str = "php_parser",
    timeout_s: int | None = None,
) -> dict[str, Any]:
    if mode == "mock":
        return _mock_ast_from_php(php_file.read_text(encoding="utf-8", errors="ignore"))

    cmd = build_php_command(
        php_bin,
        [
            "-d",
            "display_errors=0",
            "-d",
            "vld.active=0",
            "-d",
            "vld.execute=0",
            parser_script,
            php_file,
        ],
        timeout_s=timeout_s,
    )
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise ASTParseError(f"AST parse failed for {php_file}: {err}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        # Some PHP environments print warnings before/after JSON payload.
        out = proc.stdout.strip()
        start = out.find("{")
        end = out.rfind("}")
        if start != -1 and end != -1 and end > start:
            candidate = out[start : end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass
        out_preview = proc.stdout[:240].replace("\n", "\\n")
        err_preview = proc.stderr[:240].replace("\n", "\\n")
        raise ASTParseError(
            f"Invalid AST JSON output for {php_file}; stdout='{out_preview}' stderr='{err_preview}'"
        ) from exc
    return data


def _parse_php_to_ast_compat(
    php_file: Path,
    parser_script: Path,
    php_bin: str,
    mode: str,
    timeout_s: int | None,
) -> dict[str, Any]:
    try:
        return parse_php_to_ast(php_file, parser_script, php_bin, mode=mode, timeout_s=timeout_s)
    except TypeError:
        return parse_php_to_ast(php_file, parser_script, php_bin, mode=mode)


def parse_ast_batch(cfg: dict, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    project_root = Path(cfg["project_root"]).resolve()
    parser_script = project_root / cfg["php_parser"]["script_path"]
    php_bin = cfg["php_parser"]["php_bin"]
    mode = cfg["php_parser"].get("mode", "php_parser")
    timeout_s = cfg["php_parser"].get("timeout_s")
    progress_every = int(cfg.get("dataset", {}).get("progress_every", 250))
    ast_dir = ensure_dir(project_root / cfg["paths"]["ast_dir"])

    failed_log = project_root / cfg["paths"]["parse_error_log"]
    failed_log.parent.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []

    updated = []
    total = len(rows)
    for idx, row in enumerate(rows, start=1):
        sample_id = row["sample_id"]
        php_path = project_root / row["path_raw"]
        ast_path = ast_dir / f"{sample_id}.json"
        try:
            ast = _parse_php_to_ast_compat(php_path, parser_script, php_bin, mode=mode, timeout_s=timeout_s)
            ast_path.write_text(json.dumps(ast, ensure_ascii=False), encoding="utf-8")
            row["path_ast"] = str(ast_path.relative_to(project_root))
        except Exception as exc:  # noqa: BLE001
            row["path_ast"] = ""
            errors.append(f"{sample_id},{php_path},{exc}")
        updated.append(row)
        if progress_every > 0 and (idx % progress_every == 0 or idx == total):
            success = sum(1 for r in updated if r.get("path_ast"))
            print(f"[parse-ast] progress={idx}/{total} success={success}", flush=True)

    failed_log.write_text("\n".join(errors), encoding="utf-8")
    return updated
