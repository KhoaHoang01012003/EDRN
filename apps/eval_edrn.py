from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

from apps.train_edrn import EDRNSequenceClassifier, compute_lengths


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate trained EDRN checkpoint.")
    parser.add_argument("--ckpt", type=Path, required=True, help="Path to best.pt")
    parser.add_argument("--data-npz", type=Path, default=Path("data/processed/sequences_w2v.npz"))
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--split", type=str, default="val", choices=["val", "train", "test", "all"])
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--save-json", type=Path, default=None)
    parser.add_argument("--save-csv", type=Path, default=None)
    return parser.parse_args()


def build_loader(
    x: np.ndarray,
    lengths: np.ndarray,
    y: np.ndarray,
    indices: np.ndarray,
    batch_size: int,
) -> DataLoader:
    ds = TensorDataset(
        torch.from_numpy(x[indices]).float(),
        torch.from_numpy(lengths[indices]).long(),
        torch.from_numpy(y[indices]).long(),
    )
    return DataLoader(ds, batch_size=batch_size, shuffle=False, num_workers=0)


@torch.no_grad()
def run_eval(model: nn.Module, loader: DataLoader, device: torch.device) -> dict[str, object]:
    model.eval()
    total = 0
    correct = 0
    preds_all: list[np.ndarray] = []
    labels_all: list[np.ndarray] = []
    logits_all: list[np.ndarray] = []

    criterion = nn.CrossEntropyLoss(reduction="sum")
    total_loss = 0.0

    for x_b, lengths_b, y_b in loader:
        x_b = x_b.to(device)
        lengths_b = lengths_b.to(device)
        y_b = y_b.to(device)

        logits = model(x_b, lengths_b)
        loss = criterion(logits, y_b)

        pred = logits.argmax(dim=1)
        correct += int((pred == y_b).sum().item())
        total += y_b.size(0)
        total_loss += float(loss.item())

        preds_all.append(pred.cpu().numpy())
        labels_all.append(y_b.cpu().numpy())
        logits_all.append(logits.cpu().numpy())

    y_true = np.concatenate(labels_all) if labels_all else np.array([], dtype=np.int64)
    y_pred = np.concatenate(preds_all) if preds_all else np.array([], dtype=np.int64)
    logits_np = np.concatenate(logits_all) if logits_all else np.zeros((0, 0), dtype=np.float32)

    num_classes = int(max(y_true.max(initial=0), y_pred.max(initial=0))) + 1 if total > 0 else 1
    cm = np.zeros((num_classes, num_classes), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        cm[int(t), int(p)] += 1

    per_class = []
    for c in range(num_classes):
        tp = cm[c, c]
        fp = cm[:, c].sum() - tp
        fn = cm[c, :].sum() - tp
        precision = float(tp / (tp + fp)) if (tp + fp) > 0 else 0.0
        recall = float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0
        f1 = float(2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        per_class.append(
            {
                "class": c,
                "precision": precision,
                "recall": recall,
                "f1": f1,
                "support": int(cm[c, :].sum()),
            }
        )

    macro_recall = float(np.mean([row["recall"] for row in per_class])) if per_class else 0.0
    macro_f1 = float(np.mean([row["f1"] for row in per_class])) if per_class else 0.0
    pos_class = num_classes - 1
    recall_pos = float(per_class[pos_class]["recall"]) if per_class and pos_class < len(per_class) else 0.0
    f1_pos = float(per_class[pos_class]["f1"]) if per_class and pos_class < len(per_class) else 0.0
    result = {
        "loss": float(total_loss / max(1, total)),
        "accuracy": float(correct / max(1, total)),
        "recall_macro": macro_recall,
        "macro_f1": macro_f1,
        "balanced_acc": macro_recall,
        "recall_pos": recall_pos,
        "f1_pos": f1_pos,
        "num_samples": int(total),
        "confusion_matrix": cm.tolist(),
        "per_class": per_class,
        "logits_shape": list(logits_np.shape),
    }
    return result


def main() -> None:
    args = parse_args()

    ckpt = torch.load(args.ckpt, map_location="cpu")
    input_size = int(ckpt["input_size"])
    hidden_size = int(ckpt["hidden_size"])
    num_substates = int(ckpt.get("num_substates", 6))
    num_classes = int(ckpt["num_classes"])
    dropout = float(ckpt.get("dropout", 0.2))
    train_indices = np.array(ckpt.get("train_indices", []), dtype=np.int64)
    val_indices = np.array(ckpt.get("val_indices", []), dtype=np.int64)
    test_indices = np.array(ckpt.get("test_indices", []), dtype=np.int64)

    npz = np.load(args.data_npz, allow_pickle=True)
    x = npz["X"].astype(np.float32)
    y = npz["y"].astype(np.int64)
    lengths = compute_lengths(x)

    if args.split == "val":
        if len(val_indices) == 0:
            raise RuntimeError("Checkpoint does not contain val_indices.")
        indices = val_indices
    elif args.split == "train":
        if len(train_indices) == 0:
            raise RuntimeError("Checkpoint does not contain train_indices.")
        indices = train_indices
    elif args.split == "test":
        if len(test_indices) == 0:
            raise RuntimeError("Checkpoint does not contain test_indices.")
        indices = test_indices
    else:
        indices = np.arange(len(x), dtype=np.int64)

    if args.device == "cuda":
        device = torch.device("cuda")
    elif args.device == "cpu":
        device = torch.device("cpu")
    else:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    loader = build_loader(x, lengths, y, indices=indices, batch_size=args.batch_size)
    model = EDRNSequenceClassifier(
        input_size=input_size,
        hidden_size=hidden_size,
        num_substates=num_substates,
        num_classes=num_classes,
        dropout=dropout,
    ).to(device)
    model.load_state_dict(ckpt["model_state_dict"])

    result = run_eval(model, loader, device)
    result["split"] = args.split
    result["checkpoint"] = str(args.ckpt)
    result["data_npz"] = str(args.data_npz)

    print(json.dumps(result, indent=2))
    print("confusion_matrix_rows=true_labels cols=pred_labels")
    for row in result["confusion_matrix"]:
        print("  " + " ".join(f"{int(cell):6d}" for cell in row))

    if args.save_json is not None:
        args.save_json.parent.mkdir(parents=True, exist_ok=True)
        with args.save_json.open("w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        print(f"saved_eval={args.save_json}")

    save_csv = args.save_csv
    if save_csv is None:
        save_csv = args.ckpt.parent / f"eval_{args.split}.csv"
    save_csv.parent.mkdir(parents=True, exist_ok=True)
    with save_csv.open("w", encoding="utf-8", newline="") as fh:
        fieldnames = [
            "split",
            "loss",
            "accuracy",
            "recall_macro",
            "macro_f1",
            "balanced_acc",
            "recall_pos",
            "f1_pos",
            "num_samples",
            "checkpoint",
            "data_npz",
        ]
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(
            {
                "split": result["split"],
                "loss": result["loss"],
                "accuracy": result["accuracy"],
                "recall_macro": result["recall_macro"],
                "macro_f1": result["macro_f1"],
                "balanced_acc": result["balanced_acc"],
                "recall_pos": result["recall_pos"],
                "f1_pos": result["f1_pos"],
                "num_samples": result["num_samples"],
                "checkpoint": result["checkpoint"],
                "data_npz": result["data_npz"],
            }
        )
    print(f"saved_eval_csv={save_csv}")


if __name__ == "__main__":
    main()
