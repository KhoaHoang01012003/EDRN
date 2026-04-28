from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from gensim.models import Word2Vec

from src.utils import ensure_dir


def _load_sentences(project_root: Path, rows: list[dict[str, str]]) -> tuple[list[list[str]], list[dict[str, str]]]:
    sentences: list[list[str]] = []
    valid_rows: list[dict[str, str]] = []
    for row in rows:
        opcode_path = row.get("path_opcode")
        if not opcode_path:
            continue
        text = (project_root / opcode_path).read_text(encoding="utf-8", errors="ignore").strip()
        tokens = [t for t in text.split() if t]
        if not tokens:
            continue
        sentences.append(tokens)
        valid_rows.append(row)
    return sentences, valid_rows


def train_word2vec(cfg: dict, rows: list[dict[str, str]]) -> dict[str, str]:
    project_root = Path(cfg["project_root"]).resolve()
    processed_dir = ensure_dir(project_root / cfg["paths"]["processed_dir"])
    vocab_path = project_root / cfg["paths"]["opcode_vocab"]

    sentences, _valid_rows = _load_sentences(project_root, rows)
    if not sentences:
        raise RuntimeError("No opcode sequences available for Word2Vec training")

    w2v_cfg = cfg["word2vec"]
    print(
        f"[train-word2vec] sentences={len(sentences)} vector_size={int(w2v_cfg.get('vector_size', 100))}",
        flush=True,
    )
    model = Word2Vec(
        sentences=sentences,
        vector_size=int(w2v_cfg.get("vector_size", 100)),
        window=int(w2v_cfg.get("window", 5)),
        min_count=int(w2v_cfg.get("min_count", 1)),
        sg=int(w2v_cfg.get("sg", 1)),
        epochs=int(w2v_cfg.get("epochs", 20)),
        workers=int(w2v_cfg.get("workers", 1)),
        seed=int(w2v_cfg.get("seed", 42)),
    )

    model_path = processed_dir / "word2vec.model"
    emb_path = processed_dir / "embeddings.vec"
    model.save(str(model_path))
    model.wv.save_word2vec_format(str(emb_path), binary=False)

    freq = Counter(token for sent in sentences for token in sent)
    vocab_path.parent.mkdir(parents=True, exist_ok=True)
    vocab_path.write_text(json.dumps(dict(freq), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[train-word2vec] saved_model={model_path}", flush=True)

    return {
        "model_path": str(model_path.relative_to(project_root)),
        "embeddings_path": str(emb_path.relative_to(project_root)),
    }
