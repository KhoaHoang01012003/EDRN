from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import torch
from gensim.models import Word2Vec

from src.ast.parser import parse_php_to_ast
from src.astsm.simplifier import simplify_ast
from src.opcode.extractor import _extract_mock_from_ast, _extract_mock_from_astsm
from apps.train_edrn import EDRNSequenceClassifier


NORMAL_PHP = """<?php
$name = "alice";
$score = 42;
$note = $name;
?>
"""

ATTACK_PHP = """<?php
$payload = $_GET;
$cmd = $payload;
$x = $cmd;
?>
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Demo predictions for trained EDRN.")
    parser.add_argument("--ckpt", type=Path, required=True, help="Path to best.pt")
    parser.add_argument("--mode", type=str, default="single-file", choices=["single-file", "synthetic", "val-cases"])
    parser.add_argument("--php-file", type=Path, default=None, help="Path to one PHP file for prediction (single-file mode).")
    parser.add_argument("--data-npz", type=Path, default=Path("data/processed/sequences_w2v.npz"))
    parser.add_argument("--metadata-csv", type=Path, default=Path("metadata/samples.csv"))
    parser.add_argument("--w2v-model", type=Path, default=Path("data/processed/word2vec.model"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/demo_php"))
    parser.add_argument("--max-len", type=int, default=512)
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--skip-astsm", action="store_true", help="Extract mock opcodes from raw AST instead of simplified ASTSM.")
    return parser.parse_args()


def _to_vec(opcodes: list[str], w2v: Word2Vec, max_len: int) -> tuple[np.ndarray, int]:
    vecs = [w2v.wv[token] for token in opcodes if token in w2v.wv]
    if vecs:
        seq = np.array(vecs, dtype=np.float32)
    else:
        seq = np.zeros((0, w2v.wv.vector_size), dtype=np.float32)
    length = int(min(max_len, seq.shape[0]))
    out = np.zeros((max_len, w2v.wv.vector_size), dtype=np.float32)
    if length > 0:
        out[:length] = seq[:length]
    return out, max(1, length)


def _build_demo_files(out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    normal_path = out_dir / "normal.php"
    attack_path = out_dir / "attack.php"
    normal_path.write_text(NORMAL_PHP, encoding="utf-8")
    attack_path.write_text(ATTACK_PHP, encoding="utf-8")
    return normal_path, attack_path


def _extract_mock_opcodes(php_path: Path, out_dir: Path) -> list[str]:
    ast = parse_php_to_ast(
        php_file=php_path,
        parser_script=Path("unused.php"),
        php_bin="php",
        mode="mock",
    )
    ast_path = out_dir / f"{php_path.stem}.ast.json"
    ast_path.write_text(json.dumps(ast, ensure_ascii=False), encoding="utf-8")
    astsm, _state = simplify_ast(ast)
    astsm_path = out_dir / f"{php_path.stem}.astsm.json"
    astsm_path.write_text(json.dumps(astsm, ensure_ascii=False), encoding="utf-8")
    return _extract_mock_from_astsm(astsm_path)


def _extract_mock_opcodes_no_astsm(php_path: Path, out_dir: Path) -> list[str]:
    ast = parse_php_to_ast(
        php_file=php_path,
        parser_script=Path("unused.php"),
        php_bin="php",
        mode="mock",
    )
    ast_path = out_dir / f"{php_path.stem}.ast.json"
    ast_path.write_text(json.dumps(ast, ensure_ascii=False), encoding="utf-8")
    return _extract_mock_from_ast(ast_path)


def _load_model(ckpt_path: Path, device: torch.device) -> tuple[EDRNSequenceClassifier, dict]:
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
    ).to(device)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()
    return model, ckpt


def _run_synthetic_demo(args: argparse.Namespace, model: EDRNSequenceClassifier, device: torch.device) -> None:
    normal_php, attack_php = _build_demo_files(args.out_dir)
    w2v = Word2Vec.load(str(args.w2v_model))

    samples = [("normal", normal_php), ("attack", attack_php)]
    xs = []
    lengths = []
    meta: list[dict[str, object]] = []

    for tag, php_path in samples:
        if args.skip_astsm:
            opcodes = _extract_mock_opcodes_no_astsm(php_path, args.out_dir)
        else:
            opcodes = _extract_mock_opcodes(php_path, args.out_dir)
        x, l = _to_vec(opcodes, w2v=w2v, max_len=args.max_len)
        xs.append(x)
        lengths.append(l)
        meta.append({"sample": tag, "php_path": str(php_path), "opcodes": opcodes})

    x_t = torch.from_numpy(np.stack(xs)).float().to(device)
    len_t = torch.tensor(lengths, dtype=torch.long, device=device)

    with torch.no_grad():
        logits = model(x_t, len_t)
        probs = torch.softmax(logits, dim=1).cpu().numpy()
        preds = probs.argmax(axis=1)

    for i, item in enumerate(meta):
        print(f"sample={item['sample']} file={item['php_path']}")
        print(f"opcodes={item['opcodes']}")
        print(f"pred_class={int(preds[i])} probs={probs[i].round(4).tolist()}")
        print("-" * 60)


def _run_single_file_demo(args: argparse.Namespace, model: EDRNSequenceClassifier, device: torch.device) -> None:
    if args.php_file is None:
        raise ValueError("--php-file is required when --mode single-file")
    php_path = args.php_file
    if not php_path.exists():
        raise FileNotFoundError(f"PHP file not found: {php_path}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    w2v = Word2Vec.load(str(args.w2v_model))
    if args.skip_astsm:
        opcodes = _extract_mock_opcodes_no_astsm(php_path, args.out_dir)
    else:
        opcodes = _extract_mock_opcodes(php_path, args.out_dir)
    x, l = _to_vec(opcodes, w2v=w2v, max_len=args.max_len)

    x_t = torch.from_numpy(x).unsqueeze(0).float().to(device)
    len_t = torch.tensor([l], dtype=torch.long, device=device)

    with torch.no_grad():
        logits = model(x_t, len_t)
        probs = torch.softmax(logits, dim=1).cpu().numpy()[0]
        pred = int(np.argmax(probs))

    print(f"file={php_path}")
    print(f"opcodes={opcodes}")
    print(f"pred_class={pred} probs={probs.round(4).tolist()}")
    print("-" * 60)


def _read_sample_paths(metadata_csv: Path) -> dict[str, str]:
    if not metadata_csv.exists():
        return {}
    mapping: dict[str, str] = {}
    with metadata_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            sid = row.get("sample_id", "")
            raw_path = row.get("path_raw", "")
            if sid:
                mapping[sid] = raw_path
    return mapping


def _run_val_cases_demo(
    args: argparse.Namespace,
    model: EDRNSequenceClassifier,
    ckpt: dict,
    device: torch.device,
) -> None:
    npz = np.load(args.data_npz, allow_pickle=True)
    x = npz["X"].astype(np.float32)
    y = npz["y"].astype(np.int64)
    sample_ids = npz["sample_ids"].tolist()
    val_indices = np.array(ckpt.get("val_indices", []), dtype=np.int64)

    if len(val_indices) == 0:
        raise RuntimeError("Checkpoint has no val_indices. Retrain with current train_edrn.py.")

    x_val = torch.from_numpy(x[val_indices]).float().to(device)
    len_val = torch.from_numpy((np.abs(x[val_indices]).sum(axis=-1) > 0.0).sum(axis=1).astype(np.int64))
    len_val = torch.clamp(len_val, min=1).to(device)
    y_val = y[val_indices]

    with torch.no_grad():
        logits = model(x_val, len_val)
        probs = torch.softmax(logits, dim=1).cpu().numpy()
        preds = probs.argmax(axis=1)

    sid_to_path = _read_sample_paths(args.metadata_csv)
    label_name = {0: "benign", 1: "malicious"}

    picked: dict[int, tuple[int, float]] = {}
    for i, (t, p) in enumerate(zip(y_val, preds)):
        if t != p:
            continue
        confidence = float(probs[i, p])
        cls = int(t)
        if cls not in picked or confidence > picked[cls][1]:
            picked[cls] = (i, confidence)

    for cls in [0, 1]:
        if cls not in picked:
            print(f"class={cls} ({label_name.get(cls, 'unknown')}): no correct val sample found")
            print("-" * 60)
            continue
        i, conf = picked[cls]
        global_idx = int(val_indices[i])
        sid = str(sample_ids[global_idx])
        raw_path = sid_to_path.get(sid, "(path not found in metadata)")
        p = int(preds[i])
        print(f"class={cls} ({label_name.get(cls, 'unknown')})")
        print(f"sample_id={sid}")
        print(f"php_path={raw_path}")
        print(f"true={int(y_val[i])} pred={p} confidence={conf:.4f} probs={probs[i].round(4).tolist()}")
        print("-" * 60)


def main() -> None:
    args = parse_args()

    if args.device == "cuda":
        device = torch.device("cuda")
    elif args.device == "cpu":
        device = torch.device("cpu")
    else:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    model, ckpt = _load_model(args.ckpt, device)
    if args.mode == "single-file":
        _run_single_file_demo(args, model, device)
    elif args.mode == "synthetic":
        _run_synthetic_demo(args, model, device)
    else:
        _run_val_cases_demo(args, model, ckpt, device)


if __name__ == "__main__":
    main()
