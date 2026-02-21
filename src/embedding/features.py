from __future__ import annotations

from pathlib import Path

import numpy as np
from gensim.models import Word2Vec

from src.utils import ensure_dir


def _pad_sequence(seq: np.ndarray, max_len: int, dim: int) -> np.ndarray:
    out = np.zeros((max_len, dim), dtype=np.float32)
    length = min(max_len, seq.shape[0])
    if length > 0:
        out[:length] = seq[:length]
    return out


def build_features(cfg: dict, rows: list[dict[str, str]]) -> str:
    project_root = Path(cfg["project_root"]).resolve()
    processed_dir = ensure_dir(project_root / cfg["paths"]["processed_dir"])
    out_path = processed_dir / "sequences_w2v.npz"

    model_path = processed_dir / "word2vec.model"
    model = Word2Vec.load(str(model_path))
    vector_size = model.wv.vector_size

    max_len = int(cfg["features"].get("max_len", 512))

    xs = []
    ys = []
    sample_ids = []

    for row in rows:
        opcode_rel = row.get("path_opcode")
        if not opcode_rel:
            continue
        tokens = (project_root / opcode_rel).read_text(encoding="utf-8", errors="ignore").split()
        vecs = []
        for token in tokens:
            if token in model.wv:
                vecs.append(model.wv[token])
        seq = np.array(vecs, dtype=np.float32) if vecs else np.zeros((0, vector_size), dtype=np.float32)
        padded = _pad_sequence(seq, max_len=max_len, dim=vector_size)

        xs.append(padded)
        ys.append(int(row["label"]))
        sample_ids.append(row["sample_id"])

    X = np.stack(xs) if xs else np.zeros((0, max_len, vector_size), dtype=np.float32)
    y = np.array(ys, dtype=np.int64)
    ids = np.array(sample_ids, dtype=object)

    np.savez_compressed(out_path, X=X, y=y, sample_ids=ids)
    return str(out_path.relative_to(project_root))
