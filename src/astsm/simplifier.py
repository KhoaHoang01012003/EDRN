from __future__ import annotations

import base64
import codecs
import hashlib
import json
import subprocess
import urllib.parse
import zlib
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src.ast.parser import parse_php_to_ast
from src.utils import build_php_command, ensure_dir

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
    scalar_pool: dict[str, int] = field(default_factory=dict)
    scalar_use_count: dict[int, int] = field(default_factory=dict)
    scalar_ref_count: int = 0
    scalar_removed: int = 0
    custom_inline_count: int = 0
    custom_inline_failed: int = 0
    custom_active: set[str] = field(default_factory=set)


def _is_var_node(node: Any) -> bool:
    return isinstance(node, dict) and node.get("nodeType") == "Expr_Variable" and isinstance(node.get("name"), str)


def _scalar_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _register_scalar(state: ASTSMState, value: Any) -> int:
    key = _scalar_key(value)
    ref = state.scalar_pool.get(key)
    if ref is None:
        ref = len(state.scalar_pool)
        state.scalar_pool[key] = ref
        state.scalar_use_count[ref] = 0
    state.scalar_ref_count += 1
    state.scalar_use_count.setdefault(ref, 0)
    return ref


def _make_scalar_reference_node(value: Any, state: ASTSMState) -> dict[str, Any]:
    ref = _register_scalar(state, value)
    node = _to_scalar_node(value)
    node["__astsm_scalar_ref__"] = ref
    node["__astsm_scalar_value__"] = value
    return node


def _node_to_scalar(node: Any) -> Any:
    if not isinstance(node, dict):
        return None
    if "__astsm_scalar_value__" in node:
        return node["__astsm_scalar_value__"]
    ntype = node.get("nodeType", "")
    if ntype in {"Scalar_String", "Scalar_Number", "Scalar_Bool"}:
        return node.get("value")
    if ntype == "Expr_ConstFetch":
        name = str(node.get("name", "")).lower()
        if name == "true":
            return True
        if name == "false":
            return False
    return None


def _to_scalar_node(value: Any) -> dict[str, Any]:
    if isinstance(value, list):
        return {
            "nodeType": "Expr_Array",
            "items": [
                {
                    "nodeType": "Expr_ArrayItem",
                    "key": _to_scalar_node(idx),
                    "value": _to_scalar_node(item),
                }
                for idx, item in enumerate(value)
            ],
        }
    if isinstance(value, dict):
        return {
            "nodeType": "Expr_Array",
            "items": [
                {
                    "nodeType": "Expr_ArrayItem",
                    "key": _to_scalar_node(key),
                    "value": _to_scalar_node(item),
                }
                for key, item in value.items()
            ],
        }
    if isinstance(value, bool):
        return {"nodeType": "Scalar_Bool", "value": value}
    if isinstance(value, int):
        return {"nodeType": "Scalar_Number", "value": value}
    if isinstance(value, float):
        return {"nodeType": "Scalar_Number", "value": value}
    return {"nodeType": "Scalar_String", "value": str(value)}


def _to_tracked_node(value: Any, state: ASTSMState) -> dict[str, Any]:
    if isinstance(value, list):
        return {
            "nodeType": "Expr_Array",
            "items": [
                {
                    "nodeType": "Expr_ArrayItem",
                    "key": _to_tracked_node(idx, state),
                    "value": _to_tracked_node(item, state),
                }
                for idx, item in enumerate(value)
            ],
        }
    if isinstance(value, dict):
        return {
            "nodeType": "Expr_Array",
            "items": [
                {
                    "nodeType": "Expr_ArrayItem",
                    "key": _to_tracked_node(key, state),
                    "value": _to_tracked_node(item, state),
                }
                for key, item in value.items()
            ],
        }
    return _make_scalar_reference_node(value, state)


def _is_boolean_scalar(value: Any) -> bool:
    return isinstance(value, bool)


def _contains_controllable_input(node: Any) -> bool:
    if _is_var_node(node) and node["name"] in CONTROLLABLE_INPUTS:
        return True
    if isinstance(node, dict):
        return any(_contains_controllable_input(value) for value in node.values())
    if isinstance(node, list):
        return any(_contains_controllable_input(item) for item in node)
    return False


def _merge_statement_blocks(*blocks: Any) -> list[Any]:
    merged: list[Any] = []
    for block in blocks:
        if block is None:
            continue
        if isinstance(block, list):
            merged.extend(item for item in block if item is not None)
        else:
            merged.append(block)
    return merged


def _array_node_to_value(node: Any) -> Any:
    if not isinstance(node, dict) or node.get("nodeType") != "Expr_Array":
        return None

    items = node.get("items") or []
    values: dict[Any, Any] = {}
    next_index = 0
    for item in items:
        if not isinstance(item, dict):
            return None
        value = _node_to_value(item.get("value"))
        if value is None and not isinstance(value, bool):
            return None
        key_node = item.get("key")
        if key_node is None:
            key = next_index
            next_index += 1
        else:
            key = _node_to_value(key_node)
            if key is None and not isinstance(key, bool):
                return None
        values[key] = value

    if values and all(isinstance(k, int) for k in values) and sorted(values) == list(range(len(values))):
        return [values[i] for i in range(len(values))]
    return values


def _node_to_value(node: Any) -> Any:
    if isinstance(node, dict) and node.get("nodeType") == "Arg":
        return _node_to_value(node.get("value"))
    scalar = _node_to_scalar(node)
    if scalar is not None or isinstance(scalar, bool):
        return scalar
    array_value = _array_node_to_value(node)
    if array_value is not None:
        return array_value
    return None


def _to_bytes(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("latin1", errors="ignore")
    return str(value).encode("latin1", errors="ignore")


def _from_bytes(value: bytes) -> str:
    return value.decode("latin1", errors="ignore")


def _php_substr(value: Any, start: Any, length: Any | None = None) -> str:
    s = str(value)
    start_i = int(start)
    if length is None:
        return s[start_i:]
    length_i = int(length)
    if length_i >= 0:
        return s[start_i : start_i + length_i]
    if length_i == 0:
        return ""
    return s[start_i:length_i]


def _php_substr_replace(value: Any, replacement: Any, start: Any, length: Any | None = None) -> str:
    s = str(value)
    repl = str(replacement)
    start_i = int(start)
    if start_i < 0:
        start_i = max(len(s) + start_i, 0)
    if length is None:
        end_i = len(s)
    else:
        length_i = int(length)
        if length_i >= 0:
            end_i = start_i + length_i
        else:
            end_i = len(s) + length_i
    return s[:start_i] + repl + s[end_i:]


def _call_safe_function(fn_name: str, args: list[Any]) -> tuple[bool, Any]:
    try:
        if fn_name == "base64_encode":
            return True, base64.b64encode(_to_bytes(args[0])).decode("ascii")
        if fn_name == "base64_decode":
            return True, _from_bytes(base64.b64decode(_to_bytes(args[0]), validate=False))
        if fn_name == "urlencode":
            return True, urllib.parse.quote(str(args[0]), safe="")
        if fn_name == "urldecode":
            return True, urllib.parse.unquote(str(args[0]))
        if fn_name == "md5":
            return True, hashlib.md5(_to_bytes(args[0])).hexdigest()
        if fn_name == "chr":
            return True, chr(int(args[0]))
        if fn_name == "ord":
            return True, ord(str(args[0])[0])
        if fn_name == "substr":
            return True, _php_substr(args[0], args[1], args[2] if len(args) > 2 else None)
        if fn_name == "strrev":
            return True, str(args[0])[::-1]
        if fn_name == "str_rot13":
            return True, codecs.decode(str(args[0]), "rot_13")
        if fn_name == "gzinflate":
            return True, _from_bytes(zlib.decompress(_to_bytes(args[0]), -zlib.MAX_WBITS))
        if fn_name == "gzdeflate":
            compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
            return True, _from_bytes(compressor.compress(_to_bytes(args[0])) + compressor.flush())
        if fn_name == "gzcompress":
            return True, _from_bytes(zlib.compress(_to_bytes(args[0])))
        if fn_name == "gzuncompress":
            return True, _from_bytes(zlib.decompress(_to_bytes(args[0])))
        if fn_name == "trim":
            chars = str(args[1]) if len(args) > 1 else None
            return True, str(args[0]).strip(chars)
        if fn_name == "implode":
            if len(args) == 1 and isinstance(args[0], list):
                return True, "".join(str(item) for item in args[0])
            if len(args) == 2 and isinstance(args[1], list):
                return True, str(args[0]).join(str(item) for item in args[1])
            return False, None
        if fn_name == "str_replace":
            return True, str(args[2]).replace(str(args[0]), str(args[1]))
        if fn_name == "substr_replace":
            return True, _php_substr_replace(args[0], args[1], args[2], args[3] if len(args) > 3 else None)
    except Exception:  # noqa: BLE001
        return False, None
    return False, None


def _eval_safe_function_node(node: dict[str, Any], state: ASTSMState) -> dict[str, Any] | None:
    fn_name = _norm_fn_name(node.get("name"))
    if not isinstance(fn_name, str) or fn_name not in SAFE_FUNCTIONS:
        return None

    args = node.get("args") or []
    values: list[Any] = []
    for arg in args:
        value = _node_to_value(arg)
        if value is None and not isinstance(value, bool):
            return None
        values.append(value)

    ok, result = _call_safe_function(fn_name, values)
    if not ok:
        return None
    return _to_tracked_node(result, state)


def _clone_tree(node: Any) -> Any:
    return json.loads(json.dumps(node))


def _norm_fn_name(name: Any) -> str | None:
    if isinstance(name, str):
        return name.lower()
    return None


def _param_name_of(param: Any) -> str | None:
    if not isinstance(param, dict):
        return None
    var = param.get("var")
    if _is_var_node(var):
        return var["name"]
    return None


def _substitute_custom_bindings(node: Any, bindings: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_substitute_custom_bindings(item, bindings) for item in node]
    if not isinstance(node, dict):
        return node
    if _is_var_node(node) and node["name"] in bindings:
        return _clone_tree(bindings[node["name"]])

    out = dict(node)
    for key, value in list(out.items()):
        out[key] = _substitute_custom_bindings(value, bindings)
    return out


def _clone_state(state: ASTSMState) -> ASTSMState:
    return ASTSMState(
        q=dict(state.q),
        q_used=set(),
        r=dict(state.r),
        r_called=set(state.r_called),
        z=set(state.z),
        scalar_pool=dict(state.scalar_pool),
        scalar_use_count=dict(state.scalar_use_count),
        scalar_ref_count=state.scalar_ref_count,
        scalar_removed=state.scalar_removed,
        custom_inline_count=state.custom_inline_count,
        custom_inline_failed=state.custom_inline_failed,
        custom_active=set(state.custom_active),
    )


def _inline_custom_function_call(node: dict[str, Any], fn_def: dict[str, Any], state: ASTSMState) -> dict[str, Any] | None:
    fn_name = _norm_fn_name(fn_def.get("name"))
    if not fn_name or fn_name in state.custom_active:
        state.custom_inline_failed += 1
        return None

    stmts = fn_def.get("stmts", [])
    if fn_def.get("byRef") or not isinstance(stmts, list) or len(stmts) < 1:
        state.custom_inline_failed += 1
        return None

    ret_stmt = stmts[-1]
    if not isinstance(ret_stmt, dict) or ret_stmt.get("nodeType") != "Stmt_Return" or ret_stmt.get("expr") is None:
        state.custom_inline_failed += 1
        return None

    params = fn_def.get("params", [])
    args = node.get("args", [])
    if not isinstance(params, list) or not isinstance(args, list) or len(params) != len(args):
        state.custom_inline_failed += 1
        return None

    bindings: dict[str, Any] = {}
    local_state = _clone_state(state)
    local_state.custom_active.add(fn_name)

    for idx, param in enumerate(params):
        if not isinstance(param, dict) or param.get("byRef") or param.get("variadic"):
            state.custom_inline_failed += 1
            return None
        param_name = _param_name_of(param)
        if not param_name:
            state.custom_inline_failed += 1
            return None
        arg = args[idx]
        if not isinstance(arg, dict):
            state.custom_inline_failed += 1
            return None
        arg_value_node = arg.get("value")
        bindings[param_name] = _clone_tree(arg_value_node)
        arg_value = _node_to_value(arg)
        if arg_value is not None or isinstance(arg_value, bool):
            local_state.q[param_name] = arg_value
        else:
            local_state.q.pop(param_name, None)

    for stmt in stmts[:-1]:
        if not isinstance(stmt, dict) or stmt.get("nodeType") != "Stmt_Expression":
            state.custom_inline_failed += 1
            return None
        expr_stmt = stmt.get("expr")
        if not isinstance(expr_stmt, dict) or expr_stmt.get("nodeType") not in {"Expr_Assign", "Expr_AssignOp"}:
            state.custom_inline_failed += 1
            return None
        stmt_copy = _clone_tree(stmt)
        stmt_copy = _substitute_custom_bindings(stmt_copy, bindings)
        stmt_copy = _ASTSM_walk(stmt_copy, local_state)
        if stmt_copy is not None and not _is_tracked_q_binding_statement(stmt_copy):
            state.custom_inline_failed += 1
            return None

    expr = _clone_tree(ret_stmt.get("expr"))
    expr = _substitute_custom_bindings(expr, bindings)
    expr = _ASTSM_walk(expr, local_state)

    array_value = _array_node_to_value(expr)
    if array_value is not None:
        state.custom_inline_count += 1
        return _to_tracked_node(array_value, state)

    scalar_value = _node_to_scalar(expr)
    if scalar_value is not None or isinstance(scalar_value, bool):
        state.custom_inline_count += 1
        return _to_tracked_node(scalar_value, state)

    if isinstance(expr, dict):
        state.custom_inline_count += 1
        return expr

    state.custom_inline_failed += 1
    return None


def _is_scalar_expression_node(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    ntype = str(node.get("nodeType", ""))
    if ntype.startswith("Scalar_"):
        return True
    if ntype == "Expr_Array":
        return True
    if ntype == "Expr_ConstFetch":
        name = str(node.get("name", "")).lower()
        return name in {"true", "false"}
    return False


def handle_Statement(node: dict[str, Any], state: ASTSMState) -> dict[str, Any] | list[Any] | None:
    ntype = node.get("nodeType", "")

    if ntype == "Stmt_If":
        all_blocks = [node.get("stmts", [])]
        for elseif in node.get("elseifs", []):
            if isinstance(elseif, dict):
                all_blocks.append(elseif.get("stmts", []))
        else_block = node.get("else")
        if isinstance(else_block, dict):
            all_blocks.append(else_block.get("stmts", []))

        if _contains_controllable_input(node.get("cond")) or any(_contains_controllable_input(block) for block in all_blocks):
            return node

        cond_value = _node_to_scalar(node.get("cond"))
        if _is_boolean_scalar(cond_value):
            if cond_value is True:
                return _merge_statement_blocks(node.get("stmts", []))

            for elseif in node.get("elseifs", []):
                elseif_cond = _node_to_scalar(elseif.get("cond"))
                if elseif_cond is True:
                    return _merge_statement_blocks(elseif.get("stmts", []))
                if not _is_boolean_scalar(elseif_cond):
                    node["elseifs"] = [elseif]
                    node["else"] = None
                    return node

            if isinstance(else_block, dict):
                return _merge_statement_blocks(else_block.get("stmts", []))
            return None

    if ntype == "Stmt_Function":
        name = node.get("name")
        if isinstance(name, str):
            state.r[name.lower()] = node
            return None

    if ntype == "Stmt_Expression":
        expr = node.get("expr")
        if isinstance(expr, dict) and expr.get("__astsm_drop_stmt__"):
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


def handle_Expression(node: dict[str, Any], state: ASTSMState) -> dict[str, Any]:
    ntype = node.get("nodeType", "")

    if ntype == "Expr_Assign" and _is_var_node(node.get("var")):
        var_name = node["var"]["name"]
        expr = node.get("expr")
        if _is_var_node(expr) and expr["name"] in state.q:
            node["expr"] = _to_tracked_node(state.q[expr["name"]], state)
        array_value = _array_node_to_value(node.get("expr"))
        scalar_value = _node_to_scalar(node.get("expr"))
        if array_value is not None:
            state.q[var_name] = array_value
            node["__astsm_q_binding__"] = True
            node["__astsm_bound_var__"] = var_name
            return node
        if scalar_value is not None or isinstance(scalar_value, bool):
            state.q[var_name] = scalar_value
            node["__astsm_q_binding__"] = True
            node["__astsm_bound_var__"] = var_name
            return node
        state.q.pop(var_name, None)

    elif ntype == "Expr_AssignOp" and _is_var_node(node.get("var")):
        var_name = node["var"]["name"]
        expr = node.get("expr")
        if _is_var_node(expr) and expr["name"] in state.q:
            node["expr"] = _to_tracked_node(state.q[expr["name"]], state)

        left_val = state.q.get(var_name)
        right_val = _node_to_scalar(node.get("expr"))
        op = node.get("op")
        if left_val is not None and (right_val is not None or isinstance(right_val, bool)) and op:
            computed = _apply_binary(op, left_val, right_val)
            if computed is not None:
                state.q[var_name] = computed
                node["__astsm_q_binding__"] = True
                node["__astsm_bound_var__"] = var_name
                return node
        state.q.pop(var_name, None)

    elif ntype == "Expr_Variable":
        name = node.get("name")
        if isinstance(name, str) and name in state.q:
            state.q_used.add(name)
            return _to_tracked_node(state.q[name], state)

    elif ntype == "Expr_ConstFetch":
        scalar_value = _node_to_scalar(node)
        if scalar_value is not None or isinstance(scalar_value, bool):
            return _to_tracked_node(scalar_value, state)

    elif ntype.startswith("Expr_BinaryOp"):
        for side in ("left", "right"):
            item = node.get(side)
            if _is_var_node(item) and item["name"] in state.q:
                state.q_used.add(item["name"])
                node[side] = _to_tracked_node(state.q[item["name"]], state)

        left_val = _node_to_scalar(node.get("left"))
        right_val = _node_to_scalar(node.get("right"))
        if (left_val is not None or isinstance(left_val, bool)) and (right_val is not None or isinstance(right_val, bool)):
            computed = _apply_binary(ntype, left_val, right_val)
            if computed is not None:
                return _to_tracked_node(computed, state)

    elif ntype == "Expr_ArrayDimFetch":
        var = node.get("var")
        if _is_var_node(var) and var["name"] in state.q and isinstance(state.q[var["name"]], (list, dict)):
            idx = _node_to_value(node.get("dim"))
            if idx is not None or isinstance(idx, bool):
                try:
                    return _to_tracked_node(state.q[var["name"]][idx], state)
                except Exception:  # noqa: BLE001
                    pass

    elif ntype == "Expr_Array":
        array_value = _array_node_to_value(node)
        if array_value is not None:
            return _to_scalar_node(array_value)

    elif ntype == "Expr_FuncCall":
        fn_name = _norm_fn_name(node.get("name"))
        if isinstance(fn_name, str) and fn_name in state.r:
            state.r_called.add(fn_name)
            fn_def = state.r.get(fn_name)
            if isinstance(fn_def, dict):
                params = fn_def.get("params", [])
                args = node.get("args", [])
                if isinstance(params, list) and isinstance(args, list) and len(params) != len(args):
                    state.z.add(fn_name)
                    return node
                inlined = _inline_custom_function_call(node, fn_def, state)
                if inlined is not None:
                    return inlined

        evaluated = _eval_safe_function_node(node, state)
        if evaluated is not None:
            return evaluated

        if isinstance(fn_name, str) and fn_name in SAFE_FUNCTIONS:
            return node

    return node


def handle_Scalar(node: dict[str, Any], state: ASTSMState) -> dict[str, Any]:
    ntype = node.get("nodeType", "")
    if ntype == "Scalar_String":
        node["value"] = str(node.get("value", ""))
    elif ntype == "Scalar_Number":
        value = node.get("value")
        if isinstance(value, str):
            try:
                node["value"] = int(value)
            except ValueError:
                try:
                    node["value"] = float(value)
                except ValueError:
                    pass
    elif ntype == "Scalar_Bool":
        node["value"] = bool(node.get("value"))

    scalar_value = _node_to_scalar(node)
    if scalar_value is not None or isinstance(scalar_value, bool):
        return _make_scalar_reference_node(scalar_value, state)
    return node


def _collect_tracked_scalar_refs(node: Any, refs: set[int]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_tracked_scalar_refs(item, refs)
        return
    if not isinstance(node, dict):
        return
    if "__astsm_scalar_ref__" in node:
        refs.add(int(node["__astsm_scalar_ref__"]))
    for value in node.values():
        _collect_tracked_scalar_refs(value, refs)


def _is_tracked_q_binding_statement(node: Any) -> bool:
    return (
        isinstance(node, dict)
        and node.get("nodeType") == "Stmt_Expression"
        and isinstance(node.get("expr"), dict)
        and node["expr"].get("__astsm_q_binding__") is True
    )


def _collect_scalar_usage(node: Any, state: ASTSMState, count_refs: bool = True) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_scalar_usage(item, state, count_refs)
        return
    if not isinstance(node, dict):
        return

    ref = node.get("__astsm_scalar_ref__")
    if count_refs and ref is not None:
        ref_id = int(ref)
        state.scalar_use_count[ref_id] = state.scalar_use_count.get(ref_id, 0) + 1

    if node.get("nodeType") == "Stmt_Expression" and _is_scalar_expression_node(node.get("expr")):
        _collect_scalar_usage(node.get("expr"), state, count_refs=False)
        return

    for value in node.values():
        _collect_scalar_usage(value, state, count_refs=True)


def _prune_unreferenced_scalar_statements(node: Any, state: ASTSMState) -> Any:
    if isinstance(node, list):
        out: list[Any] = []
        for item in node:
            pruned = _prune_unreferenced_scalar_statements(item, state)
            if isinstance(pruned, list):
                out.extend(v for v in pruned if v is not None)
            elif pruned is not None:
                out.append(pruned)
        return out
    if not isinstance(node, dict):
        return node

    out = dict(node)
    for key, value in list(out.items()):
        out[key] = _prune_unreferenced_scalar_statements(value, state)

    if out.get("nodeType") == "Stmt_Expression" and _is_scalar_expression_node(out.get("expr")):
        refs: set[int] = set()
        _collect_tracked_scalar_refs(out.get("expr"), refs)
        if all(state.scalar_use_count.get(ref, 0) == 0 for ref in refs):
            state.scalar_removed += 1
            return None

    return out


def _prune_tracked_q_binding_statements(node: Any, state: ASTSMState) -> Any:
    if isinstance(node, list):
        out: list[Any] = []
        for item in node:
            pruned = _prune_tracked_q_binding_statements(item, state)
            if isinstance(pruned, list):
                out.extend(v for v in pruned if v is not None)
            elif pruned is not None:
                out.append(pruned)
        return out
    if not isinstance(node, dict):
        return node

    out = dict(node)
    for key, value in list(out.items()):
        out[key] = _prune_tracked_q_binding_statements(value, state)

    if _is_tracked_q_binding_statement(out):
        bound_var = out["expr"].get("__astsm_bound_var__")
        if isinstance(bound_var, str) and bound_var in state.q_used:
            return None

    return out


def _should_skip_walk_key(node: dict[str, Any], key: str) -> bool:
    ntype = str(node.get("nodeType", ""))
    if ntype == "Expr_Assign" and key == "var":
        return True
    if ntype == "Expr_AssignRef":
        return True
    if ntype.startswith("Expr_AssignOp") and key == "var":
        return True
    if ntype in {"StaticVar", "ClosureUse"} and key == "var":
        return True
    if ntype == "Stmt_Global":
        return True
    if ntype in {"Expr_PreInc", "Expr_PostInc", "Expr_PreDec", "Expr_PostDec"} and key == "var":
        return True
    if ntype == "Stmt_Foreach" and key in {"keyVar", "valueVar"}:
        return True
    if ntype == "Param" and key == "var":
        return True
    return False


def _ASTSM_walk(node: Any, state: ASTSMState) -> Any:
    if isinstance(node, list):
        new_items = []
        for item in node:
            out = _ASTSM_walk(item, state)
            if isinstance(out, list):
                new_items.extend(v for v in out if v is not None)
            elif out is not None:
                new_items.append(out)
        return new_items

    if not isinstance(node, dict):
        return node

    for key, value in list(node.items()):
        if _should_skip_walk_key(node, key):
            continue
        node[key] = _ASTSM_walk(value, state)

    ntype = str(node.get("nodeType", ""))
    if ntype.startswith("Stmt_"):
        return handle_Statement(node, state)
    if ntype.startswith("Expr_"):
        return handle_Expression(node, state)
    if ntype.startswith("Scalar_"):
        return handle_Scalar(node, state)
    return node


def ASTSM(ast: dict[str, Any], state: ASTSMState | None = None) -> tuple[dict[str, Any], ASTSMState]:
    state = state or ASTSMState()
    out = _ASTSM_walk(ast, state)
    if not isinstance(out, dict):
        out = {"nodeType": "Stmt_List", "stmts": []}
    _collect_scalar_usage(out, state)
    out = _prune_tracked_q_binding_statements(out, state)
    out = _prune_unreferenced_scalar_statements(out, state)
    if not isinstance(out, dict):
        out = {"nodeType": "Stmt_List", "stmts": []}
    out["astsm_meta"] = {
        "q_size": len(state.q),
        "r_size": len(state.r),
        "z_size": len(state.z),
        "q_used": sorted(state.q_used),
        "r_called": sorted(state.r_called),
        "scalar_pool_size": len(state.scalar_pool),
        "scalar_use_count": state.scalar_use_count,
        "scalar_ref_count": state.scalar_ref_count,
        "scalar_removed": state.scalar_removed,
        "custom_inline_count": state.custom_inline_count,
        "custom_inline_failed": state.custom_inline_failed,
    }
    return out, state


def run_ASTSM(ast: dict[str, Any]) -> tuple[dict[str, Any], ASTSMState]:
    return ASTSM(ast)


def simplify_ast(ast: dict[str, Any]) -> tuple[dict[str, Any], ASTSMState]:
    return ASTSM(ast)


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
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid ASTSM rewrite output for {php_file}: {proc.stdout[:240]!r}") from exc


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


def _simplify_astsm_row(cfg: dict, row: dict[str, str]) -> tuple[dict[str, str], str | None]:
    project_root = Path(cfg["project_root"]).resolve()
    astsm_dir = ensure_dir(project_root / cfg["paths"]["astsm_dir"])
    rewritten_dir = ensure_dir(astsm_dir.parent / "rewritten_php")
    astsm_mode = str(cfg.get("astsm", {}).get("mode", "python")).strip().lower()
    parser_cfg = cfg.get("php_parser", {})
    parser_script = project_root / str(parser_cfg.get("script_path", "scripts/php/ast_dump.php"))
    parser_mode = str(parser_cfg.get("mode", "php_parser"))
    php_bin = str(parser_cfg.get("php_bin", "php"))
    parser_timeout_s = parser_cfg.get("timeout_s")
    rewrite_script = project_root / str(cfg.get("astsm", {}).get("rewrite_script", "scripts/php/astsm_rewrite.php"))
    rewrite_timeout_s = cfg.get("astsm", {}).get("timeout_s", parser_timeout_s)

    row = dict(row)
    row["path_astsm"] = row.get("path_astsm", "")
    row["path_rewritten_php"] = row.get("path_rewritten_php", "")

    if astsm_mode in {"php_rewrite", "paper_php_rewrite"}:
        if not row.get("path_raw"):
            row["path_astsm"] = ""
            row["path_rewritten_php"] = ""
            return row, None

        php_path = project_root / row["path_raw"]
        rewritten_php = rewritten_dir / f"{row['sample_id']}.php"
        out_path = astsm_dir / f"{row['sample_id']}.json"
        try:
            _rewrite_php_with_astsm_compat(
                php_path,
                php_bin,
                rewrite_script,
                rewritten_php,
                timeout_s=rewrite_timeout_s,
            )
            ast = _parse_php_to_ast_compat(
                rewritten_php,
                parser_script,
                php_bin,
                mode=parser_mode,
                timeout_s=parser_timeout_s,
            )
            out_path.write_text(json.dumps(ast, ensure_ascii=False), encoding="utf-8")
            row["path_astsm"] = str(out_path.relative_to(project_root))
            row["path_rewritten_php"] = str(rewritten_php.relative_to(project_root))
            return row, None
        except Exception as exc:  # noqa: BLE001
            row["path_astsm"] = ""
            row["path_rewritten_php"] = ""
            return row, f"{row.get('sample_id','')},{php_path},{exc}"

    if not row.get("path_ast"):
        row["path_astsm"] = ""
        row["path_rewritten_php"] = ""
        return row, None

    ast_path = project_root / row["path_ast"]
    out_path = astsm_dir / f"{row['sample_id']}.json"
    try:
        ast = json.loads(ast_path.read_text(encoding="utf-8"))
        new_ast, _state = ASTSM(ast)
        out_path.write_text(json.dumps(new_ast, ensure_ascii=False), encoding="utf-8")
        row["path_astsm"] = str(out_path.relative_to(project_root))
        row["path_rewritten_php"] = ""
        return row, None
    except Exception as exc:  # noqa: BLE001
        row["path_astsm"] = ""
        row["path_rewritten_php"] = ""
        return row, f"{row.get('sample_id','')},{ast_path},{exc}"


def ASTSM_batch(cfg: dict, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    project_root = Path(cfg["project_root"]).resolve()
    err_log = project_root / cfg["paths"].get("astsm_error_log", "metadata/astsm_errors.log")
    err_log.parent.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    workers = max(1, int(cfg.get("astsm", {}).get("workers", 1)))

    updated = []
    if workers > 1 and len(rows) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_simplify_astsm_row, cfg, row) for row in rows]
            for future in futures:
                row, err = future.result()
                updated.append(row)
                if err:
                    errors.append(err)
    else:
        for row in rows:
            row, err = _simplify_astsm_row(cfg, row)
            updated.append(row)
            if err:
                errors.append(err)

    err_log.write_text("\n".join(errors), encoding="utf-8")
    return updated


def simplify_batch(cfg: dict, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return ASTSM_batch(cfg, rows)
