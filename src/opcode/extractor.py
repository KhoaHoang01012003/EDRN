from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from src.utils import ensure_dir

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


def _extract_with_vld(php_file: Path, php_bin: str, vld_flags: list[str]) -> list[str]:
    cmd = [php_bin, *vld_flags, str(php_file)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"VLD failed for {php_file}: {proc.stderr.strip()}")
    # VLD commonly prints opcode tables to stderr, and branch info to stdout.
    opcodes = parse_vld_output(proc.stdout + "\n" + proc.stderr)
    return opcodes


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


def _extract_mock_from_astsm(astsm_file: Path) -> list[str]:
    ast = json.loads(astsm_file.read_text(encoding="utf-8"))
    node_types = _flatten_node_types(ast)
    tokens = [NODETYPE_OPCODE[t] for t in node_types if t in NODETYPE_OPCODE]
    return tokens


def extract_opcode_batch(cfg: dict, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    project_root = Path(cfg["project_root"]).resolve()
    opcode_dir = ensure_dir(project_root / cfg["paths"]["opcode_dir"])
    err_log = project_root / cfg["paths"].get("opcode_error_log", "metadata/opcode_errors.log")
    stats_path = project_root / cfg["paths"].get("opcode_stats", "metadata/opcode_stats.json")

    mode = cfg["opcode"]["mode"]
    php_bin = cfg["opcode"].get("php_bin", "php")
    vld_flags = cfg["opcode"].get("vld_flags", ["-dvld.active=1", "-dvld.execute=0", "-f"])

    updated = []
    errors: list[str] = []
    total_files = 0
    empty_files = 0
    token_counter: Counter[str] = Counter()

    for row in rows:
        sample_id = row["sample_id"]
        out_path = opcode_dir / f"{sample_id}.txt"
        total_files += 1

        try:
            if mode == "vld":
                php_path = project_root / row["path_raw"]
                opcodes = _extract_with_vld(php_path, php_bin, vld_flags)
            elif mode == "mock_astsm":
                astsm_path = project_root / row["path_astsm"]
                opcodes = _extract_mock_from_astsm(astsm_path)
            else:
                raise ValueError(f"Unsupported opcode mode: {mode}")

            out_path.write_text(" ".join(opcodes), encoding="utf-8")
            row["path_opcode"] = str(out_path.relative_to(project_root))
            if opcodes:
                token_counter.update(opcodes)
            else:
                empty_files += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{sample_id},{row.get('path_raw','')},extract_failed,{exc}")
            row["path_opcode"] = ""
            empty_files += 1

        updated.append(row)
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
        f"unique_opcodes={stats['unique_opcodes']}"
    )
    if top10:
        print(f"[extract-opcode] top10={top10}")

    return updated
