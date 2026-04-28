from __future__ import annotations

from pathlib import Path

from src.ast.parser import parse_ast_batch
from src.astsm.simplifier import ASTSM_batch
from src.dataset.prepare import prepare_dataset
from src.embedding.features import build_features
from src.embedding.word2vec_train import train_word2vec
from src.metadata import read_samples_csv, write_samples_csv
from src.opcode.extractor import extract_opcode_batch


def _metadata_path(cfg: dict) -> Path:
    return Path(cfg["project_root"]).resolve() / cfg["paths"]["metadata_csv"]


def run_prepare_dataset(cfg: dict) -> None:
    prepare_dataset(cfg)


def run_parse_ast(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    chunk_size = int(cfg.get("dataset", {}).get("progress_every", 250))
    if chunk_size <= 0:
        chunk_size = len(rows) or 1

    updated_rows = list(rows)
    total = len(rows)
    total_chunks = (total + chunk_size - 1) // chunk_size
    for chunk_index, offset in enumerate(range(0, total, chunk_size), start=1):
        chunk = updated_rows[offset : offset + chunk_size]
        parsed_chunk = parse_ast_batch(cfg, chunk)
        updated_rows[offset : offset + len(parsed_chunk)] = parsed_chunk
        write_samples_csv(path, updated_rows)
        print(
            f"[parse-ast] chunk={chunk_index}/{total_chunks} "
            f"saved_rows={min(offset + len(parsed_chunk), total)}/{total}",
            flush=True,
        )


def run_simplify_astsm(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    chunk_size = int(cfg.get("dataset", {}).get("progress_every", 250))
    if chunk_size <= 0:
        chunk_size = len(rows) or 1

    updated_rows = list(rows)
    total = len(rows)
    total_chunks = (total + chunk_size - 1) // chunk_size
    for chunk_index, offset in enumerate(range(0, total, chunk_size), start=1):
        chunk = updated_rows[offset : offset + chunk_size]
        simplified_chunk = ASTSM_batch(cfg, chunk)
        updated_rows[offset : offset + len(simplified_chunk)] = simplified_chunk
        write_samples_csv(path, updated_rows)
        print(
            f"[simplify-astsm] chunk={chunk_index}/{total_chunks} "
            f"saved_rows={min(offset + len(simplified_chunk), total)}/{total}",
            flush=True,
        )


def run_extract_opcode(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    chunk_size = int(cfg.get("dataset", {}).get("progress_every", 250))
    if chunk_size <= 0:
        chunk_size = len(rows) or 1

    updated_rows = list(rows)
    total = len(rows)
    total_chunks = (total + chunk_size - 1) // chunk_size
    for chunk_index, offset in enumerate(range(0, total, chunk_size), start=1):
        chunk = updated_rows[offset : offset + chunk_size]
        extracted_chunk = extract_opcode_batch(cfg, chunk)
        updated_rows[offset : offset + len(extracted_chunk)] = extracted_chunk
        write_samples_csv(path, updated_rows)
        print(
            f"[extract-opcode] chunk={chunk_index}/{total_chunks} "
            f"saved_rows={min(offset + len(extracted_chunk), total)}/{total}",
            flush=True,
        )


def run_train_word2vec(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    train_word2vec(cfg, rows)


def run_build_features(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    build_features(cfg, rows)


def run_all(cfg: dict) -> None:
    run_prepare_dataset(cfg)
    run_parse_ast(cfg)
    if cfg.get("astsm", {}).get("enabled", True):
        run_simplify_astsm(cfg)
    run_extract_opcode(cfg)
    run_train_word2vec(cfg)
    run_build_features(cfg)
