from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from gensim.models import Word2Vec

from src.ast.parser import parse_php_to_ast
from src.astsm.simplifier import ASTSM
from src.opcode.extractor import _extract_mock_from_ast, _extract_mock_from_astsm, _extract_with_vld, _rewrite_php_with_astsm
from src.utils import ensure_dir, load_config, php_command_available
from apps.train_edrn import EDRNSequenceClassifier

OPCODE_REASON_HINTS = {
    "DO_FCALL": "Function call execution. In webshells this often appears around dangerous execution or obfuscation chains.",
    "FETCH_R": "Reads variable values. Suspicious when repeatedly chained from controllable input.",
    "FETCH_DIM_R": "Reads array or superglobal entries such as request parameters.",
    "JMPZ": "Conditional branch. Often used in guards, staged payload checks, or evasive logic.",
    "ASSIGN": "Assignment operation. A long chain of assignments can propagate attacker-controlled data.",
    "ASSIGN_OP": "Compound assignment. Can help build payloads incrementally.",
    "CONCAT": "String concatenation. Common in dynamic payload construction and obfuscation.",
    "RETURN": "Return flow control. Can appear in short loader-style scripts.",
    "SEND_VAL": "Constant or literal passing. Repeated literal flow may indicate payload assembly.",
}

CONTROLLABLE_INPUTS = {"_GET", "_POST", "_REQUEST", "_COOKIE", "_SESSION", "_SERVER", "_ENV"}
DANGEROUS_FUNCTIONS = {
    "eval",
    "assert",
    "exec",
    "system",
    "shell_exec",
    "passthru",
    "popen",
    "proc_open",
    "create_function",
    "call_user_func",
    "call_user_func_array",
    "base64_decode",
}


@dataclass
class OpcodeSignal:
    opcode: str
    count: int
    impact: float
    reason: str


@dataclass
class FlowStep:
    title: str
    detail: str
    severity: str
    evidence: bool


@dataclass
class ReductionStat:
    label: str
    before: int
    after: int
    delta: int


@dataclass
class ASTOverview:
    total_nodes: int
    statement_nodes: int
    expression_nodes: int
    scalar_nodes: int
    max_depth: int


@dataclass
class ScanResult:
    filename: str
    input_type: str
    verdict: str
    risk_level: str
    malicious_probability: float
    benign_probability: float
    threshold: float
    model_version: str
    scan_time_ms: int
    processing_status: str
    pipeline_mode: str
    used_astsm: bool
    opcode_mode: str
    total_opcodes: int
    opcodes: list[str]
    suspicious_opcodes: list[OpcodeSignal]
    flow_steps: list[FlowStep]
    ast_tree: dict[str, Any]
    astsm_tree: dict[str, Any]
    original_ast_nodes: int
    simplified_ast_nodes: int
    ast_reduction_ratio: float
    original_opcode_count: int
    simplified_opcode_count: int
    opcode_reduction_ratio: float
    top_ast_reductions: list[ReductionStat]
    ast_overview: ASTOverview
    astsm_overview: ASTOverview
    q_size: int
    r_size: int
    z_size: int
    quick_reasons: list[str]
    dangerous_sinks: list[str]
    external_inputs: list[str]
    rewritten_php_path: str
    stored_path: str
    analysis_path: str
    error: str = ""


class EDRNInferenceService:
    def __init__(
        self,
        ckpt_path: Path,
        w2v_model_path: Path,
        pipeline_config_path: Path,
        storage_root: Path,
        threshold: float = 0.5,
        device_name: str = "auto",
    ) -> None:
        self.ckpt_path = ckpt_path
        self.w2v_model_path = w2v_model_path
        self.pipeline_config_path = pipeline_config_path
        self.storage_root = storage_root
        self.threshold = threshold
        self.cfg = load_config(pipeline_config_path)
        cfg_project_root = Path(str(self.cfg.get("project_root", ".")))
        if cfg_project_root.is_absolute():
            self.project_root = cfg_project_root.resolve()
        else:
            self.project_root = (pipeline_config_path.parent.parent / cfg_project_root).resolve()

        if device_name == "cuda":
            self.device = torch.device("cuda")
        elif device_name == "cpu":
            self.device = torch.device("cpu")
        else:
            self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        self.model, self.ckpt = self._load_model(ckpt_path)
        self.w2v = Word2Vec.load(str(w2v_model_path))
        self.max_len = int(self.cfg.get("features", {}).get("max_len", 512))

        self.incoming_dir = ensure_dir(storage_root / "incoming")
        self.allowed_dir = ensure_dir(storage_root / "allowed")
        self.blocked_dir = ensure_dir(storage_root / "blocked")
        self.analysis_dir = ensure_dir(storage_root / "analysis")
        self._astsm_rewrite_cache: dict[str, tuple[Path, dict[str, Any]]] = {}
        self._astsm_ast_cache: dict[str, tuple[dict[str, Any], Path, dict[str, Any]]] = {}

    def _default_pipeline_mode(self) -> str:
        inference_cfg = self.cfg.get("inference", {})
        mode = str(inference_cfg.get("feature_mode", "")).strip().lower()
        if mode in {"paper_vld_astsm", "paper_astsm", "paper_ast", "vld"}:
            return mode

        opcode_mode = str(self.cfg.get("opcode", {}).get("mode", "vld")).strip().lower()
        if opcode_mode == "vld":
            return "paper_vld_astsm"
        if opcode_mode == "mock_ast":
            return "paper_ast"
        return "paper_astsm"

    def _load_model(self, ckpt_path: Path) -> tuple[EDRNSequenceClassifier, dict[str, Any]]:
        ckpt = torch.load(ckpt_path, map_location="cpu")
        model = EDRNSequenceClassifier(
            input_size=int(ckpt["input_size"]),
            hidden_size=int(ckpt["hidden_size"]),
            num_substates=int(ckpt.get("num_substates", 6)),
            num_classes=int(ckpt["num_classes"]),
            dropout=float(ckpt.get("dropout", 0.2)),
            disable_input_gate=bool(ckpt.get("disable_input_gate", False)),
            disable_forget_gate=bool(ckpt.get("disable_forget_gate", False)),
            disable_output_gate=bool(ckpt.get("disable_output_gate", False)),
            disable_tanh_gate=bool(ckpt.get("disable_tanh_gate", False)),
        ).to(self.device)
        model.load_state_dict(ckpt["model_state_dict"])
        model.eval()
        return model, ckpt

    def _model_version(self) -> str:
        return self.ckpt_path.name

    def _risk_level(self, malicious_prob: float) -> str:
        if malicious_prob >= 0.95:
            return "Critical"
        if malicious_prob >= 0.80:
            return "High"
        if malicious_prob >= self.threshold:
            return "Medium"
        return "Low"

    def _command_available(self, command: str) -> bool:
        return php_command_available(command)

    def _resolve_php_bin(self) -> str:
        astsm_cfg = self.cfg.get("astsm", {})
        parser_cfg = self.cfg.get("php_parser", {})
        opcode_cfg = self.cfg.get("opcode", {})
        for value in (
            astsm_cfg.get("php_bin"),
            parser_cfg.get("php_bin"),
            opcode_cfg.get("php_bin"),
            "php",
        ):
            if value:
                return str(value)
        return "php"

    def _ensure_rewritten_php(self, php_path: Path) -> tuple[Path, dict[str, Any]] | None:
        cache_key = str(php_path.resolve())
        cached = self._astsm_rewrite_cache.get(cache_key)
        if cached is not None:
            return cached

        astsm_cfg = self.cfg.get("astsm", {})
        astsm_mode = str(astsm_cfg.get("mode", "python")).strip().lower()
        if astsm_mode not in {"php_rewrite", "paper_php_rewrite"}:
            return None

        php_bin = self._resolve_php_bin()
        if not self._command_available(php_bin):
            return None

        rewrite_script = self.project_root / str(astsm_cfg.get("rewrite_script", "scripts/php/astsm_rewrite.php"))
        rewritten_php = self.analysis_dir / f"{php_path.stem}.astsm.rewritten.php"
        payload = _rewrite_php_with_astsm(php_path, php_bin, rewrite_script, rewritten_php)
        result = (rewritten_php, payload)
        self._astsm_rewrite_cache[cache_key] = result
        return result

    def _load_astsm_artifact(self, php_path: Path) -> tuple[dict[str, Any], Path, dict[str, Any]] | None:
        cache_key = str(php_path.resolve())
        cached = self._astsm_ast_cache.get(cache_key)
        if cached is not None:
            return cached

        rewritten = self._ensure_rewritten_php(php_path)
        if rewritten is None:
            return None

        parser_cfg = self.cfg.get("php_parser", {})
        parser_mode = str(parser_cfg.get("mode", "php_parser")).strip().lower()
        if parser_mode == "mock":
            return None

        php_bin = self._resolve_php_bin()
        if not self._command_available(php_bin):
            return None

        rewritten_php, payload = rewritten
        parser_script = self.project_root / str(parser_cfg.get("script_path", "scripts/php/ast_dump.php"))
        astsm_ast = parse_php_to_ast(php_file=rewritten_php, parser_script=parser_script, php_bin=php_bin, mode=parser_mode)
        result = (astsm_ast, rewritten_php, payload)
        self._astsm_ast_cache[cache_key] = result
        return result

    def _vectorize(self, opcodes: list[str]) -> tuple[np.ndarray, int]:
        vectors = [self.w2v.wv[token] for token in opcodes if token in self.w2v.wv]
        seq = np.array(vectors, dtype=np.float32) if vectors else np.zeros((0, self.w2v.wv.vector_size), dtype=np.float32)
        length = int(min(self.max_len, seq.shape[0]))
        out = np.zeros((self.max_len, self.w2v.wv.vector_size), dtype=np.float32)
        if length > 0:
            out[:length] = seq[:length]
        return out, max(1, length)

    def _predict_probs(self, opcodes: list[str]) -> np.ndarray:
        x, length = self._vectorize(opcodes)
        x_t = torch.from_numpy(x).unsqueeze(0).float().to(self.device)
        len_t = torch.tensor([length], dtype=torch.long, device=self.device)
        with torch.no_grad():
            logits = self.model(x_t, len_t)
            probs = torch.softmax(logits, dim=1).cpu().numpy()[0]
        return probs

    def _format_expr(self, node: Any) -> str:
        if isinstance(node, dict):
            ntype = str(node.get("nodeType", ""))
            if ntype in {"Name", "Identifier", "VarLikeIdentifier"}:
                return str(node.get("name", "?"))
            if ntype == "Arg":
                return self._format_expr(node.get("value"))
            if ntype == "Expr_Variable":
                return f"${node.get('name', '?')}"
            if ntype == "Expr_ArrayDimFetch":
                var = self._format_expr(node.get("var"))
                dim = self._format_expr(node.get("dim"))
                return f"{var}[{dim}]"
            if ntype == "Expr_PropertyFetch":
                var = self._format_expr(node.get("var"))
                name = self._format_expr(node.get("name"))
                return f"{var}->{name}"
            if ntype == "Expr_StaticPropertyFetch":
                cls = self._format_expr(node.get("class"))
                name = self._format_expr(node.get("name"))
                return f"{cls}::${name}"
            if ntype == "Expr_MethodCall":
                var = self._format_expr(node.get("var"))
                name = self._format_expr(node.get("name"))
                args = ", ".join(self._format_expr(arg) for arg in (node.get("args") or [])[:4])
                return f"{var}->{name}({args})"
            if ntype == "Expr_StaticCall":
                cls = self._format_expr(node.get("class"))
                name = self._format_expr(node.get("name"))
                args = ", ".join(self._format_expr(arg) for arg in (node.get("args") or [])[:4])
                return f"{cls}::{name}({args})"
            if ntype == "Expr_FuncCall":
                fn_name = self._format_expr(node.get("name"))
                args = ", ".join(self._format_expr(arg) for arg in (node.get("args") or [])[:4])
                return f"{fn_name}({args})"
            if ntype == "Expr_ConstFetch":
                return self._format_expr(node.get("name"))
            if ntype == "Expr_Isset":
                vars_rendered = ", ".join(self._format_expr(item) for item in (node.get("vars") or [])[:4])
                return f"isset({vars_rendered})"
            if ntype == "Expr_BooleanNot":
                return "!" + self._format_expr(node.get("expr"))
            if ntype == "Expr_Assign":
                return f"{self._format_expr(node.get('var'))} = {self._format_expr(node.get('expr'))}"
            if ntype == "Expr_AssignOp":
                return f"{self._format_expr(node.get('var'))} ?= {self._format_expr(node.get('expr'))}"
            if ntype.startswith("Scalar_"):
                return repr(node.get("value"))
            if ntype.startswith("Expr_BinaryOp"):
                left = self._format_expr(node.get("left"))
                right = self._format_expr(node.get("right"))
                op_map = {
                    "Expr_BinaryOp_Concat": ".",
                    "Expr_BinaryOp_Plus": "+",
                    "Expr_BinaryOp_Minus": "-",
                    "Expr_BinaryOp_Mul": "*",
                    "Expr_BinaryOp_Div": "/",
                    "Expr_BinaryOp_Identical": "===",
                    "Expr_BinaryOp_NotIdentical": "!==",
                    "Expr_BinaryOp_Equal": "==",
                    "Expr_BinaryOp_NotEqual": "!=",
                    "Expr_BinaryOp_Smaller": "<",
                    "Expr_BinaryOp_SmallerOrEqual": "<=",
                    "Expr_BinaryOp_Greater": ">",
                    "Expr_BinaryOp_GreaterOrEqual": ">=",
                    "Expr_BinaryOp_BooleanAnd": "&&",
                    "Expr_BinaryOp_BooleanOr": "||",
                }
                op = op_map.get(ntype, "op")
                return f"{left} {op} {right}"
            if ntype == "Expr_Array":
                items = []
                for item in (node.get("items") or [])[:4]:
                    if not isinstance(item, dict):
                        continue
                    key = item.get("key")
                    value = item.get("value")
                    if key is None:
                        items.append(self._format_expr(value))
                    else:
                        items.append(f"{self._format_expr(key)} => {self._format_expr(value)}")
                return "[" + ", ".join(items) + (", ..." if len(node.get("items") or []) > 4 else "") + "]"
            if "expr" in node:
                return self._format_expr(node.get("expr"))
            if "value" in node:
                return repr(node.get("value"))
            return ntype
        if isinstance(node, list):
            return ", ".join(self._format_expr(item) for item in node[:3])
        if node is None:
            return "null"
        return str(node)

    def _contains_controllable_input(self, node: Any) -> bool:
        if isinstance(node, dict):
            if node.get("nodeType") == "Expr_Variable" and str(node.get("name")) in CONTROLLABLE_INPUTS:
                return True
            return any(self._contains_controllable_input(value) for value in node.values())
        if isinstance(node, list):
            return any(self._contains_controllable_input(item) for item in node)
        return False

    def _contains_dangerous_function(self, node: Any) -> bool:
        if isinstance(node, dict):
            if node.get("nodeType") == "Expr_FuncCall" and str(node.get("name", "")).lower() in DANGEROUS_FUNCTIONS:
                return True
            return any(self._contains_dangerous_function(value) for value in node.values())
        if isinstance(node, list):
            return any(self._contains_dangerous_function(item) for item in node)
        return False

    def _collect_flow_steps(self, node: Any, steps: list[FlowStep]) -> None:
        if isinstance(node, list):
            for item in node:
                self._collect_flow_steps(item, steps)
            return
        if not isinstance(node, dict):
            return

        ntype = str(node.get("nodeType", ""))

        if ntype == "Expr_Assign":
            target = self._format_expr(node.get("var"))
            expr = node.get("expr")
            source = self._format_expr(expr)
            evidence = self._contains_controllable_input(expr) or self._contains_dangerous_function(expr)
            severity = "danger" if evidence else "normal"
            detail = f"{target} receives {source}"
            if self._contains_controllable_input(expr):
                detail += " from controllable input"
            steps.append(FlowStep("Assignment", detail, severity, evidence))

        elif ntype == "Expr_AssignOp":
            target = self._format_expr(node.get("var"))
            expr = self._format_expr(node.get("expr"))
            evidence = self._contains_controllable_input(node.get("expr"))
            severity = "danger" if evidence else "normal"
            steps.append(FlowStep("Compound assignment", f"{target} is updated using {expr}", severity, evidence))

        elif ntype == "Expr_FuncCall":
            fn_name = self._format_expr(node.get("name"))
            args = node.get("args") or []
            rendered_args = ", ".join(self._format_expr(arg) for arg in args[:4]) or "no args"
            evidence = fn_name.lower() in DANGEROUS_FUNCTIONS or self._contains_controllable_input(args)
            severity = "danger" if evidence else "normal"
            detail = f"{fn_name}({rendered_args})"
            if fn_name.lower() in DANGEROUS_FUNCTIONS:
                detail += " invokes a dangerous sink"
            elif self._contains_controllable_input(args):
                detail += " consumes controllable input"
            steps.append(FlowStep("Function call", detail, severity, evidence))

        elif ntype in {"Stmt_If", "Stmt_ElseIf"}:
            cond = self._format_expr(node.get("cond"))
            evidence = self._contains_controllable_input(node.get("cond")) or self._contains_dangerous_function(node.get("cond"))
            severity = "danger" if evidence else "info"
            detail = f"Branch condition checks {cond}"
            if evidence:
                detail += " with attacker-influenced data"
            steps.append(FlowStep("Conditional branch", detail, severity, evidence))

        elif ntype == "Stmt_Return":
            expr = self._format_expr(node.get("expr"))
            evidence = self._contains_controllable_input(node.get("expr")) or self._contains_dangerous_function(node.get("expr"))
            severity = "danger" if evidence else "info"
            steps.append(FlowStep("Return", f"Returns {expr}", severity, evidence))

        for value in node.values():
            self._collect_flow_steps(value, steps)

    def _build_flow_steps(self, ast: dict[str, Any]) -> list[FlowStep]:
        steps: list[FlowStep] = []
        self._collect_flow_steps(ast, steps)
        if not steps:
            return [FlowStep("No flow extracted", "The parser did not emit a usable execution/data-flow trace for this sample.", "info", False)]
        return steps

    def _summarize_ast_node(
        self,
        node: Any,
        *,
        depth: int = 0,
        max_depth: int = 6,
        max_children: int = 10,
    ) -> dict[str, Any] | None:
        if depth > max_depth:
            return {"label": "...", "children": []}

        if isinstance(node, dict):
            label = str(node.get("nodeType", "Node"))
            if label == "Expr_Variable":
                label = f"Variable ${node.get('name', '?')}"
            elif label == "Expr_FuncCall":
                label = f"FuncCall {node.get('name', 'unknown')}"
            elif label.startswith("Scalar_"):
                value = node.get("value")
                label = f"{label}: {value!r}"

            children: list[dict[str, Any]] = []
            for key, value in node.items():
                if key in {"nodeType", "attributes"}:
                    continue
                child_summary = self._summarize_ast_node(
                    value,
                    depth=depth + 1,
                    max_depth=max_depth,
                    max_children=max_children,
                )
                if child_summary is not None:
                    if not isinstance(value, (dict, list)):
                        child_summary = {
                            "label": f"{key}: {value}",
                            "children": [],
                        }
                    elif key not in {"stmts", "expr", "cond", "left", "right", "var", "args", "name"}:
                        child_summary["label"] = f"{key} -> {child_summary['label']}"
                    children.append(child_summary)
                if len(children) >= max_children:
                    children.append({"label": "...", "children": []})
                    break
            return {"label": label, "children": children}

        if isinstance(node, list):
            children: list[dict[str, Any]] = []
            for item in node[:max_children]:
                child_summary = self._summarize_ast_node(
                    item,
                    depth=depth + 1,
                    max_depth=max_depth,
                    max_children=max_children,
                )
                if child_summary is not None:
                    children.append(child_summary)
            if len(node) > max_children:
                children.append({"label": "...", "children": []})
            if not children:
                return None
            return {"label": f"List[{len(node)}]", "children": children}

        return None

    def _load_ast_views(self, php_path: Path, use_astsm: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            ast = self._parse_ast(php_path)
            ast_tree = self._summarize_ast_node(ast) or {"label": "AST unavailable", "children": []}
            ast_total, _ = self._count_ast_nodes(ast)
            ast_tree = dict(ast_tree)
            ast_tree["label"] = f"{ast_tree.get('label', 'AST')} | nodes={ast_total}"

            if use_astsm:
                artifact = self._load_astsm_artifact(php_path)
                if artifact is not None:
                    astsm_source = artifact[0]
                else:
                    astsm_source, _state = ASTSM(ast)
                astsm_tree = self._summarize_ast_node(astsm_source) or {"label": "ASTSM tree unavailable", "children": []}
                astsm_total, _ = self._count_ast_nodes(astsm_source)
                astsm_tree = dict(astsm_tree)
                astsm_tree["label"] = f"{astsm_tree.get('label', 'ASTSM')} | nodes={astsm_total}"
            else:
                astsm_tree = {"label": "ASTSM disabled in current mode", "children": []}

            return ast_tree, astsm_tree
        except Exception as exc:  # noqa: BLE001
            ast_fallback = {"label": f"AST unavailable: {exc}", "children": []}
            astsm_fallback = {"label": f"ASTSM unavailable: {exc}", "children": []}
            return ast_fallback, astsm_fallback

    def _count_ast_nodes(self, node: Any, counts: dict[str, int] | None = None) -> tuple[int, dict[str, int]]:
        if counts is None:
            counts = {}
        total = 0
        if isinstance(node, dict):
            ntype = str(node.get("nodeType", ""))
            if ntype:
                counts[ntype] = counts.get(ntype, 0) + 1
                total += 1
            for value in node.values():
                child_total, _ = self._count_ast_nodes(value, counts)
                total += child_total
        elif isinstance(node, list):
            for item in node:
                child_total, _ = self._count_ast_nodes(item, counts)
                total += child_total
        return total, counts

    def _ast_overview(self, node: Any) -> ASTOverview:
        stats = {"total": 0, "stmt": 0, "expr": 0, "scalar": 0, "max_depth": 0}

        def walk(value: Any, depth: int) -> None:
            stats["max_depth"] = max(stats["max_depth"], depth)
            if isinstance(value, dict):
                ntype = str(value.get("nodeType", ""))
                if ntype:
                    stats["total"] += 1
                    if ntype.startswith("Stmt_"):
                        stats["stmt"] += 1
                    elif ntype.startswith("Expr_"):
                        stats["expr"] += 1
                    elif ntype.startswith("Scalar_"):
                        stats["scalar"] += 1
                for child in value.values():
                    walk(child, depth + 1)
            elif isinstance(value, list):
                for item in value:
                    walk(item, depth + 1)

        walk(node, 0)
        return ASTOverview(
            total_nodes=stats["total"],
            statement_nodes=stats["stmt"],
            expression_nodes=stats["expr"],
            scalar_nodes=stats["scalar"],
            max_depth=stats["max_depth"],
        )

    def _safe_ratio_reduction(self, before: int, after: int) -> float:
        if before <= 0:
            return 0.0
        return max(0.0, (before - after) / before)

    def _top_ast_reductions(self, before_counts: dict[str, int], after_counts: dict[str, int], top_k: int = 5) -> list[ReductionStat]:
        stats: list[ReductionStat] = []
        labels = set(before_counts) | set(after_counts)
        for label in labels:
            before = before_counts.get(label, 0)
            after = after_counts.get(label, 0)
            delta = before - after
            if delta > 0:
                stats.append(ReductionStat(label=label, before=before, after=after, delta=delta))
        stats.sort(key=lambda item: (item.delta, item.before), reverse=True)
        return stats[:top_k]

    def _collect_observations(self, node: Any, sinks: set[str], inputs: set[str]) -> None:
        if isinstance(node, dict):
            ntype = str(node.get("nodeType", ""))
            if ntype == "Expr_FuncCall":
                fn_name = self._format_expr(node.get("name")).lower()
                if fn_name in DANGEROUS_FUNCTIONS:
                    sinks.add(fn_name)
            if ntype == "Expr_Variable":
                name = str(node.get("name", ""))
                if name in CONTROLLABLE_INPUTS:
                    inputs.add(f"${name}")
            for value in node.values():
                self._collect_observations(value, sinks, inputs)
        elif isinstance(node, list):
            for item in node:
                self._collect_observations(item, sinks, inputs)

    def _quick_reasons(
        self,
        *,
        malicious_prob: float,
        sinks: set[str],
        inputs: set[str],
        suspicious: list[OpcodeSignal],
        opcode_reduction_ratio: float,
        used_astsm: bool,
    ) -> list[str]:
        reasons: list[str] = []
        if sinks:
            reasons.append("Dangerous sink detected: " + ", ".join(sorted(sinks)[:3]))
        if inputs:
            reasons.append("External input detected: " + ", ".join(sorted(inputs)[:3]))
        if suspicious:
            top = suspicious[0]
            reasons.append(f"Top opcode contributor: {top.opcode} (impact {top.impact:.4f})")
        if used_astsm and opcode_reduction_ratio > 0:
            reasons.append(f"ASTSM reduced opcode length by {opcode_reduction_ratio * 100:.2f}%")
        reasons.append(f"Model malicious confidence: {malicious_prob:.4f}")
        return reasons[:5]

    def _analyze_effectiveness(self, php_path: Path, pipeline_mode: str, effective_astsm: bool) -> dict[str, Any]:
        ast = self._parse_ast(php_path)
        ast_total, ast_counts = self._count_ast_nodes(ast)
        ast_overview = self._ast_overview(ast)

        astsm_total = ast_total
        astsm_counts = dict(ast_counts)
        astsm_overview = ast_overview
        q_size = 0
        r_size = 0
        z_size = 0
        astsm_artifact = self._load_astsm_artifact(php_path) if effective_astsm else None
        if effective_astsm:
            if astsm_artifact is not None:
                astsm = astsm_artifact[0]
                payload = astsm_artifact[2]
                astsm_total, astsm_counts = self._count_ast_nodes(astsm)
                astsm_overview = self._ast_overview(astsm)
                q_size = int(payload.get("q_size", 0))
                r_size = int(payload.get("r_size", 0))
                z_size = int(payload.get("z_size", 0))
            else:
                astsm, _state = ASTSM(ast)
                astsm_total, astsm_counts = self._count_ast_nodes(astsm)
                astsm_overview = self._ast_overview(astsm)
                q_size = len(_state.q)
                r_size = len(_state.r)
                z_size = len(_state.z)

        original_opcode_count = 0
        simplified_opcode_count = 0
        opcode_cfg = self.cfg.get("opcode", {})
        php_bin = str(opcode_cfg.get("php_bin", "php"))
        vld_flags = list(opcode_cfg.get("vld_flags", ["-dvld.active=1", "-dvld.execute=0", "-f"]))
        php_available = self._command_available(php_bin)

        try:
            if pipeline_mode == "paper_vld_astsm" and php_available:
                original_opcode_count = len(_extract_with_vld(php_path, php_bin, vld_flags))
                rewritten = self._ensure_rewritten_php(php_path)
                if rewritten is not None:
                    simplified_opcode_count = len(_extract_with_vld(rewritten[0], php_bin, vld_flags))
                else:
                    simplified_opcode_count = original_opcode_count
            else:
                ast_path = self.analysis_dir / f"{php_path.stem}.ast.metrics.json"
                ast_path.write_text(json.dumps(ast, ensure_ascii=False, indent=2), encoding="utf-8")
                original_opcode_count = len(_extract_mock_from_ast(ast_path))
                if effective_astsm:
                    if astsm_artifact is not None:
                        astsm = astsm_artifact[0]
                    else:
                        astsm = ASTSM(ast)[0]
                    astsm_path = self.analysis_dir / f"{php_path.stem}.astsm.metrics.json"
                    astsm_path.write_text(json.dumps(astsm, ensure_ascii=False, indent=2), encoding="utf-8")
                    simplified_opcode_count = len(_extract_mock_from_astsm(astsm_path))
                else:
                    simplified_opcode_count = original_opcode_count
        except Exception:
            original_opcode_count = 0
            simplified_opcode_count = 0

        return {
            "original_ast_nodes": ast_total,
            "simplified_ast_nodes": astsm_total,
            "ast_reduction_ratio": self._safe_ratio_reduction(ast_total, astsm_total),
            "original_opcode_count": original_opcode_count,
            "simplified_opcode_count": simplified_opcode_count,
            "opcode_reduction_ratio": self._safe_ratio_reduction(original_opcode_count, simplified_opcode_count),
            "top_ast_reductions": self._top_ast_reductions(ast_counts, astsm_counts),
            "ast_overview": ast_overview,
            "astsm_overview": astsm_overview,
            "q_size": q_size,
            "r_size": r_size,
            "z_size": z_size,
        }

    def _build_opcode_flow_steps(self, opcodes: list[str]) -> list[FlowStep]:
        steps: list[FlowStep] = []
        for index, opcode in enumerate(opcodes[:24], start=1):
            evidence = opcode in {"FETCH_R", "FETCH_DIM_R", "DO_FCALL", "CONCAT"}
            severity = "danger" if evidence else "normal"
            detail = OPCODE_REASON_HINTS.get(opcode, "Observed during opcode extraction.")
            steps.append(FlowStep(f"Opcode {index}", f"{opcode}: {detail}", severity, evidence))
        return steps

    def _load_flow_steps(self, php_path: Path, use_astsm: bool, opcodes: list[str]) -> list[FlowStep]:
        parser_cfg = self.cfg.get("php_parser", {})
        parser_script = self.project_root / str(parser_cfg.get("script_path", "scripts/php/ast_dump.php"))
        php_bin = str(parser_cfg.get("php_bin", "php"))
        parser_mode = str(parser_cfg.get("mode", "php_parser"))
        if parser_mode != "mock" and not self._command_available(php_bin):
            parser_mode = "mock"
            php_bin = "php"

        try:
            ast = parse_php_to_ast(php_file=php_path, parser_script=parser_script, php_bin=php_bin, mode=parser_mode)
            if use_astsm:
                artifact = self._load_astsm_artifact(php_path)
                working_ast = artifact[0] if artifact is not None else ASTSM(ast)[0]
            else:
                working_ast = ast
            return self._build_flow_steps(working_ast)
        except Exception:
            return self._build_opcode_flow_steps(opcodes)

    def _parse_ast(self, php_path: Path) -> dict[str, Any]:
        parser_cfg = self.cfg.get("php_parser", {})
        parser_script = self.project_root / str(parser_cfg.get("script_path", "scripts/php/ast_dump.php"))
        php_bin = str(parser_cfg.get("php_bin", "php"))
        parser_mode = str(parser_cfg.get("mode", "php_parser"))
        if parser_mode != "mock" and not self._command_available(php_bin):
            parser_mode = "mock"
            php_bin = "php"
        return parse_php_to_ast(php_file=php_path, parser_script=parser_script, php_bin=php_bin, mode=parser_mode)

    def _extract_opcodes(self, php_path: Path, pipeline_mode: str) -> tuple[list[str], str, bool]:
        if pipeline_mode == "paper_vld_astsm":
            opcode_cfg = self.cfg.get("opcode", {})
            php_bin = str(opcode_cfg.get("php_bin", "php"))
            vld_flags = list(opcode_cfg.get("vld_flags", ["-dvld.active=1", "-dvld.execute=0", "-f"]))
            if not self._command_available(php_bin):
                return self._extract_opcodes_with_parser_fallback(
                    php_path=php_path,
                    use_astsm=True,
                    fallback_suffix="fallback_no_php_for_paper_vld_astsm",
                )

            rewritten = self._ensure_rewritten_php(php_path)
            if rewritten is None:
                return self._extract_opcodes_with_parser_fallback(
                    php_path=php_path,
                    use_astsm=True,
                    fallback_suffix="fallback_no_rewrite_for_paper_vld_astsm",
                )
            return _extract_with_vld(rewritten[0], php_bin, vld_flags), "paper_vld_astsm", True

        if pipeline_mode == "paper_astsm":
            ast = self._parse_ast(php_path)
            ast_path = self.analysis_dir / f"{php_path.stem}.ast.json"
            ast_path.write_text(json.dumps(ast, ensure_ascii=False, indent=2), encoding="utf-8")

            artifact = self._load_astsm_artifact(php_path)
            if artifact is not None:
                astsm = artifact[0]
            else:
                astsm, _state = ASTSM(ast)
            astsm_path = self.analysis_dir / f"{php_path.stem}.astsm.json"
            astsm_path.write_text(json.dumps(astsm, ensure_ascii=False, indent=2), encoding="utf-8")
            return _extract_mock_from_astsm(astsm_path), "paper_astsm_tokens", True

        if pipeline_mode == "paper_ast":
            ast = self._parse_ast(php_path)
            ast_path = self.analysis_dir / f"{php_path.stem}.ast.json"
            ast_path.write_text(json.dumps(ast, ensure_ascii=False, indent=2), encoding="utf-8")
            return _extract_mock_from_ast(ast_path), "paper_ast_tokens", False

        opcode_cfg = self.cfg.get("opcode", {})
        opcode_mode = str(opcode_cfg.get("mode", "vld"))

        if opcode_mode == "vld":
            php_bin = str(opcode_cfg.get("php_bin", "php"))
            vld_flags = list(opcode_cfg.get("vld_flags", ["-dvld.active=1", "-dvld.execute=0", "-f"]))
            if self._command_available(php_bin):
                return _extract_with_vld(php_path, php_bin, vld_flags), opcode_mode, False
            return self._extract_opcodes_with_parser_fallback(
                php_path=php_path,
                use_astsm=True,
                fallback_suffix="fallback_no_php_for_vld",
            )
        return self._extract_opcodes_with_parser_fallback(
            php_path=php_path,
            use_astsm=True,
            fallback_suffix="fallback_mock_parser",
        )

    def _extract_opcodes_with_parser_fallback(
        self,
        php_path: Path,
        use_astsm: bool,
        fallback_suffix: str,
    ) -> tuple[list[str], str, bool]:
        ast = parse_php_to_ast(php_file=php_path, parser_script=Path("unused"), php_bin="php", mode="mock")
        ast_path = self.analysis_dir / f"{php_path.stem}.ast.json"
        ast_path.write_text(json.dumps(ast, ensure_ascii=False, indent=2), encoding="utf-8")

        if use_astsm:
            astsm, _state = ASTSM(ast)
            astsm_path = self.analysis_dir / f"{php_path.stem}.astsm.json"
            astsm_path.write_text(json.dumps(astsm, ensure_ascii=False, indent=2), encoding="utf-8")
            return _extract_mock_from_astsm(astsm_path), "paper_astsm_" + fallback_suffix, True

        return _extract_mock_from_ast(ast_path), "paper_ast_" + fallback_suffix, False

    def _explain_opcodes(self, opcodes: list[str], base_mal_prob: float, top_k: int = 10) -> list[OpcodeSignal]:
        if not opcodes:
            return []

        counts: dict[str, int] = {}
        for opcode in opcodes:
            counts[opcode] = counts.get(opcode, 0) + 1

        signals: list[OpcodeSignal] = []
        unique_opcodes = list(counts.keys())
        for opcode in unique_opcodes:
            filtered = [item for item in opcodes if item != opcode]
            if filtered == opcodes:
                continue
            new_probs = self._predict_probs(filtered) if filtered else np.array([1.0, 0.0], dtype=np.float32)
            malicious_prob = float(new_probs[1]) if len(new_probs) > 1 else float(new_probs[0])
            impact = base_mal_prob - malicious_prob
            reason = OPCODE_REASON_HINTS.get(opcode, "This opcode had measurable influence on the malicious score.")
            signals.append(
                OpcodeSignal(
                    opcode=opcode,
                    count=counts[opcode],
                    impact=impact,
                    reason=reason,
                )
            )

        signals.sort(key=lambda item: (item.impact, item.count), reverse=True)
        return signals[:top_k]

    def scan_file(
        self,
        uploaded_path: Path,
        original_filename: str,
        input_type: str = "upload",
        use_astsm: bool | None = None,
        feature_mode: str | None = None,
    ) -> ScanResult:
        if feature_mode is None:
            if use_astsm is None:
                pipeline_mode = self._default_pipeline_mode()
            else:
                pipeline_mode = "paper_astsm" if use_astsm else "paper_ast"
        else:
            pipeline_mode = str(feature_mode).strip().lower()
            if pipeline_mode not in {"paper_vld_astsm", "paper_astsm", "paper_ast", "vld"}:
                raise ValueError(f"Unsupported feature mode: {feature_mode}")

        use_astsm = pipeline_mode in {"paper_vld_astsm", "paper_astsm"}

        started_at = time.perf_counter()
        try:
            opcodes, opcode_mode, effective_astsm = self._extract_opcodes(uploaded_path, pipeline_mode=pipeline_mode)
            probs = self._predict_probs(opcodes)
            benign_prob = float(probs[0]) if len(probs) > 1 else 1.0 - float(probs[0])
            malicious_prob = float(probs[1]) if len(probs) > 1 else float(probs[0])
            verdict = "block" if malicious_prob >= self.threshold else "allow"
            suspicious = self._explain_opcodes(opcodes, base_mal_prob=malicious_prob)
            flow_steps = self._load_flow_steps(uploaded_path, use_astsm=effective_astsm, opcodes=opcodes)
            ast_tree, astsm_tree = self._load_ast_views(uploaded_path, use_astsm=effective_astsm)
            effectiveness = self._analyze_effectiveness(uploaded_path, pipeline_mode=pipeline_mode, effective_astsm=effective_astsm)
            ast_for_obs = self._parse_ast(uploaded_path)
            sinks: set[str] = set()
            inputs: set[str] = set()
            self._collect_observations(ast_for_obs, sinks, inputs)
            quick_reasons = self._quick_reasons(
                malicious_prob=malicious_prob,
                sinks=sinks,
                inputs=inputs,
                suspicious=suspicious,
                opcode_reduction_ratio=float(effectiveness["opcode_reduction_ratio"]),
                used_astsm=effective_astsm,
            )
            processing_status = "Partial analysis" if "fallback" in opcode_mode else "Success"
            dest_dir = self.blocked_dir if verdict == "block" else self.allowed_dir
            stored_path = dest_dir / uploaded_path.name
            shutil.move(str(uploaded_path), stored_path)

            rewritten_php_path = ""
            if pipeline_mode == "paper_vld_astsm":
                rewritten = self._ensure_rewritten_php(uploaded_path)
                if rewritten is not None:
                    rewritten_php_path = str(rewritten[0])

            result = ScanResult(
                filename=original_filename,
                input_type=input_type,
                verdict=verdict,
                risk_level=self._risk_level(malicious_prob),
                malicious_probability=malicious_prob,
                benign_probability=benign_prob,
                threshold=self.threshold,
                model_version=self._model_version(),
                scan_time_ms=int((time.perf_counter() - started_at) * 1000),
                processing_status=processing_status,
                pipeline_mode=pipeline_mode,
                used_astsm=effective_astsm,
                opcode_mode=opcode_mode,
                total_opcodes=len(opcodes),
                opcodes=opcodes,
                suspicious_opcodes=suspicious,
                flow_steps=flow_steps,
                ast_tree=ast_tree,
                astsm_tree=astsm_tree,
                original_ast_nodes=int(effectiveness["original_ast_nodes"]),
                simplified_ast_nodes=int(effectiveness["simplified_ast_nodes"]),
                ast_reduction_ratio=float(effectiveness["ast_reduction_ratio"]),
                original_opcode_count=int(effectiveness["original_opcode_count"]),
                simplified_opcode_count=int(effectiveness["simplified_opcode_count"]),
                opcode_reduction_ratio=float(effectiveness["opcode_reduction_ratio"]),
                top_ast_reductions=effectiveness["top_ast_reductions"],
                ast_overview=effectiveness["ast_overview"],
                astsm_overview=effectiveness["astsm_overview"],
                q_size=int(effectiveness["q_size"]),
                r_size=int(effectiveness["r_size"]),
                z_size=int(effectiveness["z_size"]),
                quick_reasons=quick_reasons,
                dangerous_sinks=sorted(sinks),
                external_inputs=sorted(inputs),
                rewritten_php_path=rewritten_php_path,
                stored_path=str(stored_path),
                analysis_path=str(self._write_analysis_json(
                    original_filename,
                    input_type,
                    verdict,
                    self._risk_level(malicious_prob),
                    stored_path,
                    opcodes,
                    suspicious,
                    flow_steps,
                    malicious_prob,
                    benign_prob,
                    self._model_version(),
                    int((time.perf_counter() - started_at) * 1000),
                    processing_status,
                    pipeline_mode,
                    effective_astsm,
                    opcode_mode,
                    rewritten_php_path,
                    ast_tree,
                    astsm_tree,
                    effectiveness,
                    effectiveness["ast_overview"],
                    effectiveness["astsm_overview"],
                    int(effectiveness["q_size"]),
                    int(effectiveness["r_size"]),
                    int(effectiveness["z_size"]),
                    quick_reasons,
                    sorted(sinks),
                    sorted(inputs),
                )),
            )
            return result
        except Exception as exc:  # noqa: BLE001
            blocked_path = self.blocked_dir / uploaded_path.name
            if uploaded_path.exists():
                shutil.move(str(uploaded_path), blocked_path)
            result = ScanResult(
                filename=original_filename,
                input_type=input_type,
                verdict="block",
                risk_level="Critical",
                malicious_probability=1.0,
                benign_probability=0.0,
                threshold=self.threshold,
                model_version=self._model_version(),
                scan_time_ms=int((time.perf_counter() - started_at) * 1000),
                processing_status="Failed",
                pipeline_mode=pipeline_mode,
                used_astsm=use_astsm,
                opcode_mode="error",
                total_opcodes=0,
                opcodes=[],
                suspicious_opcodes=[],
                flow_steps=[],
                ast_tree={"label": "AST unavailable", "children": []},
                astsm_tree={"label": "ASTSM tree unavailable", "children": []},
                original_ast_nodes=0,
                simplified_ast_nodes=0,
                ast_reduction_ratio=0.0,
                original_opcode_count=0,
                simplified_opcode_count=0,
                opcode_reduction_ratio=0.0,
                top_ast_reductions=[],
                ast_overview=ASTOverview(0, 0, 0, 0, 0),
                astsm_overview=ASTOverview(0, 0, 0, 0, 0),
                q_size=0,
                r_size=0,
                z_size=0,
                quick_reasons=[],
                dangerous_sinks=[],
                external_inputs=[],
                rewritten_php_path="",
                stored_path=str(blocked_path),
                analysis_path="",
                error=str(exc),
            )
            return result

    def _write_analysis_json(
        self,
        filename: str,
        input_type: str,
        verdict: str,
        risk_level: str,
        stored_path: Path,
        opcodes: list[str],
        suspicious: list[OpcodeSignal],
        flow_steps: list[FlowStep],
        malicious_prob: float,
        benign_prob: float,
        model_version: str,
        scan_time_ms: int,
        processing_status: str,
        pipeline_mode: str,
        use_astsm: bool,
        opcode_mode: str,
        rewritten_php_path: str,
        ast_tree: dict[str, Any] | None = None,
        astsm_tree: dict[str, Any] | None = None,
        effectiveness: dict[str, Any] | None = None,
        ast_overview: ASTOverview | None = None,
        astsm_overview: ASTOverview | None = None,
        q_size: int = 0,
        r_size: int = 0,
        z_size: int = 0,
        quick_reasons: list[str] | None = None,
        dangerous_sinks: list[str] | None = None,
        external_inputs: list[str] | None = None,
    ) -> Path:
        analysis_path = self.analysis_dir / f"{stored_path.stem}.analysis.json"
        payload = {
            "filename": filename,
            "input_type": input_type,
            "verdict": verdict,
            "risk_level": risk_level,
            "stored_path": str(stored_path),
            "malicious_probability": malicious_prob,
            "benign_probability": benign_prob,
            "threshold": self.threshold,
            "model_version": model_version,
            "scan_time_ms": scan_time_ms,
            "processing_status": processing_status,
            "pipeline_mode": pipeline_mode,
            "used_astsm": use_astsm,
            "opcode_mode": opcode_mode,
            "rewritten_php_path": rewritten_php_path,
            "ast_tree": ast_tree or {},
            "astsm_tree": astsm_tree or {},
            "original_ast_nodes": int((effectiveness or {}).get("original_ast_nodes", 0)),
            "simplified_ast_nodes": int((effectiveness or {}).get("simplified_ast_nodes", 0)),
            "ast_reduction_ratio": float((effectiveness or {}).get("ast_reduction_ratio", 0.0)),
            "original_opcode_count": int((effectiveness or {}).get("original_opcode_count", 0)),
            "simplified_opcode_count": int((effectiveness or {}).get("simplified_opcode_count", 0)),
            "opcode_reduction_ratio": float((effectiveness or {}).get("opcode_reduction_ratio", 0.0)),
            "top_ast_reductions": [asdict(item) for item in (effectiveness or {}).get("top_ast_reductions", [])],
            "ast_overview": asdict(ast_overview) if ast_overview else asdict(ASTOverview(0, 0, 0, 0, 0)),
            "astsm_overview": asdict(astsm_overview) if astsm_overview else asdict(ASTOverview(0, 0, 0, 0, 0)),
            "q_size": q_size,
            "r_size": r_size,
            "z_size": z_size,
            "quick_reasons": quick_reasons or [],
            "dangerous_sinks": dangerous_sinks or [],
            "external_inputs": external_inputs or [],
            "total_opcodes": len(opcodes),
            "opcodes": opcodes,
            "suspicious_opcodes": [asdict(item) for item in suspicious],
            "flow_steps": [asdict(item) for item in flow_steps],
        }
        analysis_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return analysis_path



