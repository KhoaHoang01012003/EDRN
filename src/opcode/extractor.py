from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src.utils import build_php_command, ensure_dir

OPCODE_RE = re.compile(r"^[A-Z_]+$")
MARKERS = {"E", "I", "O", "*", ">", ">>"}

NODETYPE_OPCODE = {
    "Expr_Assign": "ASSIGN",
    "Expr_AssignOp": "ASSIGN_OP",
    "Expr_BinaryOp_Concat": "CONCAT",
    "Expr_BinaryOp_Plus": "ADD",
    "Expr_FuncCall": "DO_FCALL",
    "Expr_Variable": "FETCH_R",
    "Stmt_If": "JMPZ",
    "Stmt_ElseIf": "JMPZ",
    "Stmt_Return": "RETURN",
    "Scalar_String": "SEND_VAL",
    "Scalar_Number": "SEND_VAL",
    "Expr_ArrayDimFetch": "FETCH_DIM_R",
}


def parse_vld_output(output: str) -> list[str]:
    opcodes: list[str] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split()
        if not parts[0].isdigit():
            continue

        for token in parts[1:]:
            if token.isdigit() or token in MARKERS:
                continue
            if OPCODE_RE.fullmatch(token):
                opcodes.append(token)
            break
    return opcodes


def _extract_with_vld(php_file: Path, php_bin: str, vld_flags: list[str], timeout_s: int | None = None) -> list[str]:
    cmd = build_php_command(php_bin, [*vld_flags, php_file], timeout_s=timeout_s)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"VLD failed for {php_file}: {proc.stderr.strip()}")
    # VLD commonly prints opcode tables to stderr, and branch info to stdout.
    opcodes = parse_vld_output(proc.stdout + "\n" + proc.stderr)
    return opcodes


def _extract_with_vld_compat(php_file: Path, php_bin: str, vld_flags: list[str], timeout_s: int | None = None) -> list[str]:
    try:
        return _extract_with_vld(php_file, php_bin, vld_flags, timeout_s=timeout_s)
    except TypeError:
        return _extract_with_vld(php_file, php_bin, vld_flags)


def _rewrite_php_with_astsm(
    php_file: Path,
    php_bin: str,
    rewrite_script: Path,
    output_php: Path,
    timeout_s: int | None = None,
) -> dict[str, Any]:
    output_php.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_php_command(
        php_bin,
        [
            "-d",
            "display_errors=0",
            "-d",
            "vld.active=0",
            "-d",
            "vld.execute=0",
            rewrite_script,
            php_file,
            output_php,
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
        raise RuntimeError(f"ASTSM rewrite failed for {php_file}: {(proc.stderr or proc.stdout).strip()}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid ASTSM rewrite output for {php_file}: {proc.stdout[:240]!r}") from exc
    return payload


def _rewrite_php_with_astsm_compat(
    php_file: Path,
    php_bin: str,
    rewrite_script: Path,
    output_php: Path,
    timeout_s: int | None = None,
) -> dict[str, Any]:
    try:
        return _rewrite_php_with_astsm(php_file, php_bin, rewrite_script, output_php, timeout_s=timeout_s)
    except TypeError:
        return _rewrite_php_with_astsm(php_file, php_bin, rewrite_script, output_php)


def _flatten_node_types(node) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        ntype = node.get("nodeType")
        if isinstance(ntype, str):
            out.append(ntype)
        for value in node.values():
            out.extend(_flatten_node_types(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_flatten_node_types(item))
    return out


def _extract_mock_from_ast_json(ast_json_file: Path) -> list[str]:
    ast = json.loads(ast_json_file.read_text(encoding="utf-8"))
    node_types = _flatten_node_types(ast)
    tokens = [NODETYPE_OPCODE[t] for t in node_types if t in NODETYPE_OPCODE]
    return tokens


def _extract_mock_from_astsm(astsm_file: Path) -> list[str]:
    return _extract_mock_from_ast_json(astsm_file)


def _extract_mock_from_ast(ast_file: Path) -> list[str]:
    return _extract_mock_from_ast_json(ast_file)


def _extract_opcode_row(cfg: dict, row: dict[str, str]) -> tuple[dict[str, str], list[str] | None, str | None]:
    project_root = Path(cfg["project_root"]).resolve()
    opcode_dir = ensure_dir(project_root / cfg["paths"]["opcode_dir"])
    rewritten_dir = ensure_dir(opcode_dir.parent / "rewritten_php")

    mode = cfg["opcode"]["mode"]
    php_bin = cfg["opcode"].get("php_bin", "php")
    vld_flags = cfg["opcode"].get("vld_flags", ["-dvld.active=1", "-dvld.execute=0", "-f"])
    timeout_s = cfg["opcode"].get("timeout_s")
    rewrite_script = project_root / "scripts/php/astsm_rewrite.php"

    row = dict(row)
    out_path = opcode_dir / f"{row['sample_id']}.txt"
    try:
        if mode == "vld":
            php_path = project_root / row["path_raw"]
            opcodes = _extract_with_vld_compat(php_path, php_bin, vld_flags, timeout_s=timeout_s)
            row["path_rewritten_php"] = ""
        elif mode == "paper_vld_astsm":
            rewritten_rel = str(row.get("path_rewritten_php", "")).strip()
            rewritten_php = project_root / rewritten_rel if rewritten_rel else rewritten_dir / f"{row['sample_id']}.php"
            if not rewritten_rel or not rewritten_php.exists():
                php_path = project_root / row["path_raw"]
                _rewrite_php_with_astsm_compat(
                    php_path,
                    php_bin,
                    rewrite_script,
                    rewritten_php,
                    timeout_s=timeout_s,
                )
            opcodes = _extract_with_vld_compat(rewritten_php, php_bin, vld_flags, timeout_s=timeout_s)
            row["path_rewritten_php"] = str(rewritten_php.relative_to(project_root))
        elif mode == "mock_astsm":
            astsm_path = project_root / row["path_astsm"]
            opcodes = _extract_mock_from_astsm(astsm_path)
            row["path_rewritten_php"] = ""
        elif mode == "mock_ast":
            ast_path = project_root / row["path_ast"]
            opcodes = _extract_mock_from_ast(ast_path)
            row["path_rewritten_php"] = ""
        else:
            raise ValueError(f"Unsupported opcode mode: {mode}")

        out_path.write_text(" ".join(opcodes), encoding="utf-8")
        row["path_opcode"] = str(out_path.relative_to(project_root))
        return row, opcodes, None
    except Exception as exc:  # noqa: BLE001
        row["path_rewritten_php"] = ""
        row["path_opcode"] = ""
        out_path.write_text("", encoding="utf-8")
        return row, None, f"{row.get('sample_id','')},{row.get('path_raw','')},extract_failed,{exc}"


def extract_opcode_batch(cfg: dict, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    project_root = Path(cfg["project_root"]).resolve()
    opcode_dir = ensure_dir(project_root / cfg["paths"]["opcode_dir"])
    rewritten_dir = ensure_dir(opcode_dir.parent / "rewritten_php")
    err_log = project_root / cfg["paths"].get("opcode_error_log", "metadata/opcode_errors.log")
    stats_path = project_root / cfg["paths"].get("opcode_stats", "metadata/opcode_stats.json")

    progress_every = int(cfg["opcode"].get("progress_every", 250))
    workers = max(1, int(cfg.get("opcode", {}).get("workers", 1)))

    updated = []
    errors: list[str] = []
    total_files = 0
    empty_files = 0
    token_counter: Counter[str] = Counter()

    total = len(rows)
    if workers > 1 and len(rows) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_extract_opcode_row, cfg, row) for row in rows]
            for future in futures:
                row, opcodes, err = future.result()
                total_files += 1
                if err:
                    errors.append(err)
                    empty_files += 1
                elif opcodes is not None and opcodes:
                    token_counter.update(opcodes)
                else:
                    empty_files += 1
                updated.append(row)
                if progress_every > 0 and total_files % progress_every == 0:
                    print(
                        "[extract-opcode] "
                        f"progress={total_files}/{total} "
                        f"non_empty={total_files-empty_files} "
                        f"empty={empty_files}",
                        flush=True,
                    )
    else:
        for row in rows:
            total_files += 1
            row, opcodes, err = _extract_opcode_row(cfg, row)
            if err:
                errors.append(err)
                empty_files += 1
            elif opcodes is not None and opcodes:
                token_counter.update(opcodes)
            else:
                empty_files += 1
            updated.append(row)
            if progress_every > 0 and total_files % progress_every == 0:
                print(
                    "[extract-opcode] "
                    f"progress={total_files}/{total} "
                    f"non_empty={total_files-empty_files} "
                    f"empty={empty_files}",
                    flush=True,
                )
    err_log.parent.mkdir(parents=True, exist_ok=True)
    err_log.write_text("\n".join(errors), encoding="utf-8")

    stats = {
        "total_files": total_files,
        "empty_files": empty_files,
        "non_empty_files": total_files - empty_files,
        "empty_ratio": (empty_files / total_files) if total_files else 0.0,
        "unique_opcodes": len(token_counter),
        "top_opcodes": token_counter.most_common(30),
    }
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    top10 = ", ".join([f"{op}:{cnt}" for op, cnt in token_counter.most_common(10)])
    print(
        "[extract-opcode] "
        f"total={stats['total_files']} "
        f"empty={stats['empty_files']} "
        f"non_empty={stats['non_empty_files']} "
        f"unique_opcodes={stats['unique_opcodes']}",
        flush=True,
    )
    if top10:
        print(f"[extract-opcode] top10={top10}", flush=True)

    return updated
