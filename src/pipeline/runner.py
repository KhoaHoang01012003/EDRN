from __future__ import annotations

from pathlib import Path

from src.ast.parser import parse_ast_batch
from src.astsm.simplifier import simplify_batch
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
    rows = parse_ast_batch(cfg, rows)
    write_samples_csv(path, rows)


def run_simplify_astsm(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    rows = simplify_batch(cfg, rows)
    write_samples_csv(path, rows)


def run_extract_opcode(cfg: dict) -> None:
    path = _metadata_path(cfg)
    rows = read_samples_csv(path)
    rows = extract_opcode_batch(cfg, rows)
    write_samples_csv(path, rows)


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
    run_simplify_astsm(cfg)
    run_extract_opcode(cfg)
    run_train_word2vec(cfg)
    run_build_features(cfg)
