from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.utils import ensure_dir

SAFE_FUNCTIONS = {
    "base64_encode",
    "base64_decode",
    "urlencode",
    "urldecode",
    "md5",
    "chr",
    "ord",
    "substr",
    "strrev",
    "str_rot13",
    "gzinflate",
    "gzdeflate",
    "gzcompress",
    "gzuncompress",
    "trim",
    "implode",
    "str_replace",
    "substr_replace",
}

CONTROLLABLE_INPUTS = {"_GET", "_POST", "_REQUEST", "_COOKIE", "_SESSION", "_SERVER", "_ENV"}


@dataclass
class ASTSMState:
    q: dict[str, Any] = field(default_factory=dict)
    q_used: set[str] = field(default_factory=set)
    r: dict[str, Any] = field(default_factory=dict)
    r_called: set[str] = field(default_factory=set)
    z: set[str] = field(default_factory=set)


def _is_var_node(node: Any) -> bool:
    return isinstance(node, dict) and node.get("nodeType") == "Expr_Variable" and isinstance(node.get("name"), str)


def _node_to_scalar(node: Any) -> Any:
    if not isinstance(node, dict):
        return None
    ntype = node.get("nodeType", "")
    if ntype in {"Scalar_String", "Scalar_Number", "Scalar_Bool"}:
        return node.get("value")
    return None


def _to_scalar_node(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"nodeType": "Scalar_Bool", "value": value}
    if isinstance(value, int):
        return {"nodeType": "Scalar_Number", "value": value}
    return {"nodeType": "Scalar_String", "value": str(value)}


def _contains_controllable_input(node: Any) -> bool:
    if isinstance(node, dict):
        if node.get("nodeType") == "Expr_Variable" and str(node.get("name")) in CONTROLLABLE_INPUTS:
            return True
        return any(_contains_controllable_input(v) for v in node.values())
    if isinstance(node, list):
        return any(_contains_controllable_input(v) for v in node)
    return False


def _simplify_statement(node: dict[str, Any], state: ASTSMState) -> dict[str, Any] | None:
    ntype = node.get("nodeType", "")

    if ntype.startswith("Stmt_If") or ntype in {"Stmt_ElseIf", "Stmt_Else"}:
        expr = node.get("cond") or node.get("expr")
        if _contains_controllable_input(expr):
            node["cond"] = {"nodeType": "Scalar_Bool", "value": True}

    if ntype == "Stmt_Function":
        name = node.get("name")
        if isinstance(name, str):
            state.r[name] = node
            return None

    return node


def _apply_binary(op: str, left: Any, right: Any) -> Any:
    try:
        if op == "Expr_BinaryOp_Plus":
            return left + right
        if op == "Expr_BinaryOp_Concat":
            return f"{left}{right}"
        if op == "Expr_BinaryOp_Minus":
            return left - right
        if op == "Expr_BinaryOp_Mul":
            return left * right
    except Exception:  # noqa: BLE001
        return None
    return None


def _simplify_expression(node: dict[str, Any], state: ASTSMState) -> dict[str, Any]:
    ntype = node.get("nodeType", "")

    if ntype == "Expr_Assign" and _is_var_node(node.get("var")):
        var_name = node["var"]["name"]
        expr = node.get("expr")
        if _is_var_node(expr) and expr["name"] in state.q:
            node["expr"] = _to_scalar_node(state.q[expr["name"]])
        scalar_value = _node_to_scalar(node.get("expr"))
        if scalar_value is not None:
            state.q[var_name] = scalar_value

    elif ntype == "Expr_AssignOp" and _is_var_node(node.get("var")):
        var_name = node["var"]["name"]
        expr = node.get("expr")
        if _is_var_node(expr) and expr["name"] in state.q:
            node["expr"] = _to_scalar_node(state.q[expr["name"]])

        left_val = state.q.get(var_name)
        right_val = _node_to_scalar(node.get("expr"))
        op = node.get("op")
        if left_val is not None and right_val is not None and op:
            computed = _apply_binary(op, left_val, right_val)
            if computed is not None:
                state.q[var_name] = computed
                node["expr"] = _to_scalar_node(computed)

    elif ntype.startswith("Expr_BinaryOp"):
        for side in ("left", "right"):
            item = node.get(side)
            if _is_var_node(item) and item["name"] in state.q:
                state.q_used.add(item["name"])
                node[side] = _to_scalar_node(state.q[item["name"]])

        left_val = _node_to_scalar(node.get("left"))
        right_val = _node_to_scalar(node.get("right"))
        if left_val is not None and right_val is not None:
            computed = _apply_binary(ntype, left_val, right_val)
            if computed is not None:
                return _to_scalar_node(computed)

    elif ntype == "Expr_ArrayDimFetch":
        var = node.get("var")
        if _is_var_node(var) and var["name"] in state.q and isinstance(state.q[var["name"]], list):
            idx_node = node.get("dim")
            idx = _node_to_scalar(idx_node)
            if isinstance(idx, int):
                try:
                    return _to_scalar_node(state.q[var["name"]][idx])
                except Exception:  # noqa: BLE001
                    pass

    elif ntype == "Expr_FuncCall":
        fn_name = node.get("name")
        args = node.get("args") or []
        if isinstance(fn_name, str) and fn_name in state.r:
            state.r_called.add(fn_name)
        if isinstance(fn_name, str) and fn_name in SAFE_FUNCTIONS:
            # keep safe function calls as-is for later opcode extraction
            return node
        if isinstance(fn_name, str):
            state.z.add(fn_name)

    return node


def _simplify_scalar(node: dict[str, Any], _state: ASTSMState) -> dict[str, Any]:
    ntype = node.get("nodeType", "")
    if ntype == "Scalar_String":
        node["value"] = str(node.get("value", ""))
    elif ntype == "Scalar_Number":
        value = node.get("value")
        if isinstance(value, str) and value.isdigit():
            node["value"] = int(value)
    elif ntype == "Scalar_Bool":
        node["value"] = bool(node.get("value"))
    return node


def _walk(node: Any, state: ASTSMState) -> Any:
    if isinstance(node, list):
        new_items = []
        for item in node:
            out = _walk(item, state)
            if out is not None:
                new_items.append(out)
        return new_items

    if not isinstance(node, dict):
        return node

    for key, value in list(node.items()):
        node[key] = _walk(value, state)

    ntype = str(node.get("nodeType", ""))
    if ntype.startswith("Stmt_"):
        return _simplify_statement(node, state)
    if ntype.startswith("Expr_"):
        return _simplify_expression(node, state)
    if ntype.startswith("Scalar_"):
        return _simplify_scalar(node, state)
    return node


def simplify_ast(ast: dict[str, Any]) -> tuple[dict[str, Any], ASTSMState]:
    state = ASTSMState()
    out = _walk(ast, state)
    if not isinstance(out, dict):
        out = {"nodeType": "Stmt_List", "stmts": []}
    out["astsm_meta"] = {
        "q_size": len(state.q),
        "r_size": len(state.r),
        "z_size": len(state.z),
        "q_used": sorted(state.q_used),
        "r_called": sorted(state.r_called),
    }
    return out, state


def simplify_batch(cfg: dict, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    project_root = Path(cfg["project_root"]).resolve()
    astsm_dir = ensure_dir(project_root / cfg["paths"]["astsm_dir"])

    updated = []
    for row in rows:
        if not row.get("path_ast"):
            updated.append(row)
            continue

        ast_path = project_root / row["path_ast"]
        ast = json.loads(ast_path.read_text(encoding="utf-8"))
        new_ast, _state = simplify_ast(ast)

        out_path = astsm_dir / f"{row['sample_id']}.json"
        out_path.write_text(json.dumps(new_ast, ensure_ascii=False), encoding="utf-8")
        row["path_astsm"] = str(out_path.relative_to(project_root))
        updated.append(row)

    return updated
