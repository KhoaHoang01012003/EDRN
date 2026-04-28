from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset
from tqdm.auto import tqdm

from edrn_model import EDRN


class EDRNSequenceClassifier(nn.Module):
    def __init__(
        self,
        input_size: int,
        hidden_size: int,
        num_substates: int,
        num_classes: int,
        dropout: float = 0.2,
        disable_input_gate: bool = False,
        disable_forget_gate: bool = False,
        disable_output_gate: bool = False,
        disable_tanh_gate: bool = False,
    ) -> None:
        super().__init__()
        self.encoder = EDRN(
            input_size=input_size,
            hidden_size=hidden_size,
            num_substates=num_substates,
            disable_input_gate=disable_input_gate,
            disable_forget_gate=disable_forget_gate,
            disable_output_gate=disable_output_gate,
            disable_tanh_gate=disable_tanh_gate,
        )
        self.dropout = nn.Dropout(dropout)
        self.classifier = nn.Linear(hidden_size, num_classes)

    def forward(self, seqs: torch.Tensor, lengths: torch.Tensor) -> torch.Tensor:
        outputs, _ = self.encoder(seqs, lengths=lengths)
        mask = (
            torch.arange(outputs.size(1), device=outputs.device).unsqueeze(0)
            < lengths.unsqueeze(1)
        )
        mask = mask.unsqueeze(-1).float()
        pooled = (outputs * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1.0)
        pooled = self.dropout(pooled)
        return self.classifier(pooled)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train EDRN on precomputed Word2Vec sequences.")
    parser.add_argument("--data-npz", type=Path, default=Path("data/processed/sequences_w2v.npz"))
    parser.add_argument("--out-dir", type=Path, default=Path("runs/edrn"))
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--hidden-size", type=int, default=35)
    parser.add_argument("--num-substates", type=int, default=6)
    parser.add_argument("--dropout", type=float, default=0.2)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-2)
    parser.add_argument("--val-ratio", type=float, default=0.2)
    parser.add_argument("--test-ratio", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-samples", type=int, default=0)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--pin-memory", action="store_true")
    parser.add_argument("--prefetch-factor", type=int, default=2)
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--amp", type=str, default="auto", choices=["auto", "on", "off"])
    parser.add_argument("--class-weight", type=str, default="auto", choices=["auto", "none"])
    parser.add_argument("--select-metric", type=str, default="val_f1_pos", choices=["val_loss", "val_f1_pos"])
    parser.add_argument("--early-stop-patience", type=int, default=0, help="Stop if selected metric does not improve for N epochs (0 disables).")
    parser.add_argument("--early-stop-min-delta", type=float, default=1e-4, help="Minimum improvement to reset patience.")
    parser.add_argument("--print-each-epoch", action="store_true")
    parser.add_argument("--progress", action="store_true", help="Show tqdm progress bars")
    parser.add_argument("--disable-input-gate", action="store_true")
    parser.add_argument("--disable-forget-gate", action="store_true")
    parser.add_argument("--disable-output-gate", action="store_true")
    parser.add_argument("--disable-tanh-gate", action="store_true")
    parser.add_argument("--feature-mode", type=str, default="", help="Feature pipeline used to build the training NPZ, e.g. paper_vld_astsm.")
    parser.add_argument("--w2v-model-path", type=str, default="", help="Word2Vec model path used to build the training NPZ.")
    return parser.parse_args()


def set_seed(seed: int) -> None:
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def compute_lengths(x: np.ndarray) -> np.ndarray:
    token_mask = np.abs(x).sum(axis=-1) > 0.0
    lengths = token_mask.sum(axis=1).astype(np.int64)
    return lengths


def stratified_split_indices(
    y: np.ndarray,
    val_ratio: float,
    test_ratio: float,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if not 0.0 <= test_ratio < 1.0:
        raise ValueError("--test-ratio must be in [0, 1)")
    if not 0.0 < val_ratio < 1.0:
        raise ValueError("--val-ratio must be in (0, 1)")
    if val_ratio + test_ratio >= 1.0:
        raise ValueError("--val-ratio + --test-ratio must be < 1.0")
    rng = np.random.default_rng(seed)

    train_idx: list[np.ndarray] = []
    val_idx: list[np.ndarray] = []
    test_idx: list[np.ndarray] = []
    for c in np.unique(y):
        cls_idx = np.where(y == c)[0]
        rng.shuffle(cls_idx)
        n_total = len(cls_idx)
        n_val = int(round(n_total * val_ratio))
        n_test = int(round(n_total * test_ratio))

        if n_total >= 3:
            n_val = max(1, n_val) if val_ratio > 0 else 0
            n_test = max(1, n_test) if test_ratio > 0 else 0
            while n_val + n_test >= n_total:
                if n_test > n_val and n_test > 0:
                    n_test -= 1
                elif n_val > 0:
                    n_val -= 1
                else:
                    break
        else:
            n_val = min(n_val, max(0, n_total - 1))
            n_test = min(n_test, max(0, n_total - 1 - n_val))

        val_idx.append(cls_idx[:n_val])
        test_idx.append(cls_idx[n_val : n_val + n_test])
        train_idx.append(cls_idx[n_val + n_test :])

    train = np.concatenate(train_idx)
    val = np.concatenate(val_idx)
    test = np.concatenate(test_idx) if test_idx else np.array([], dtype=np.int64)
    rng.shuffle(train)
    rng.shuffle(val)
    rng.shuffle(test)
    return train, val, test


def make_loader(
    x: np.ndarray,
    lengths: np.ndarray,
    y: np.ndarray,
    indices: np.ndarray,
    batch_size: int,
    shuffle: bool,
    num_workers: int,
    pin_memory: bool,
    prefetch_factor: int,
) -> DataLoader:
    x_t = torch.from_numpy(x[indices]).float()
    lengths_t = torch.from_numpy(lengths[indices]).long()
    y_t = torch.from_numpy(y[indices]).long()
    ds = TensorDataset(x_t, lengths_t, y_t)
    kwargs: dict[str, object] = {
        "batch_size": batch_size,
        "shuffle": shuffle,
        "num_workers": num_workers,
        "pin_memory": pin_memory,
    }
    if num_workers > 0:
        kwargs["persistent_workers"] = True
        kwargs["prefetch_factor"] = max(1, prefetch_factor)
    return DataLoader(ds, **kwargs)


def compute_classification_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    num_classes: int,
) -> dict[str, float]:
    if y_true.size == 0:
        return {
            "accuracy": 0.0,
            "recall_macro": 0.0,
            "f1_macro": 0.0,
            "balanced_acc": 0.0,
            "recall_pos": 0.0,
            "f1_pos": 0.0,
        }

    cm = np.zeros((num_classes, num_classes), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        cm[int(t), int(p)] += 1

    precisions: list[float] = []
    recalls: list[float] = []
    f1s: list[float] = []
    for c in range(num_classes):
        tp = cm[c, c]
        fp = cm[:, c].sum() - tp
        fn = cm[c, :].sum() - tp
        precision = float(tp / (tp + fp)) if (tp + fp) > 0 else 0.0
        recall = float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0
        f1 = float(2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        precisions.append(precision)
        recalls.append(recall)
        f1s.append(f1)

    pos_class = num_classes - 1
    return {
        "accuracy": float((y_true == y_pred).mean()),
        "recall_macro": float(np.mean(recalls)),
        "f1_macro": float(np.mean(f1s)),
        "balanced_acc": float(np.mean(recalls)),
        "recall_pos": float(recalls[pos_class]) if pos_class < len(recalls) else 0.0,
        "f1_pos": float(f1s[pos_class]) if pos_class < len(f1s) else 0.0,
    }


@torch.no_grad()
def evaluate(
    model: nn.Module,
    loader: DataLoader,
    criterion: nn.Module,
    device: torch.device,
    use_amp: bool,
) -> dict[str, float]:
    model.eval()
    total_loss = 0.0
    y_true_all: list[np.ndarray] = []
    y_pred_all: list[np.ndarray] = []
    total = 0
    for x, lengths, y in loader:
        x = x.to(device)
        lengths = lengths.to(device)
        y = y.to(device)

        with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
            logits = model(x, lengths)
            loss = criterion(logits, y)
        preds = logits.argmax(dim=1)
        total_loss += float(loss.item()) * y.size(0)
        y_true_all.append(y.cpu().numpy())
        y_pred_all.append(preds.cpu().numpy())
        total += y.size(0)

    y_true = np.concatenate(y_true_all) if y_true_all else np.array([], dtype=np.int64)
    y_pred = np.concatenate(y_pred_all) if y_pred_all else np.array([], dtype=np.int64)
    num_classes = int(max(y_true.max(initial=0), y_pred.max(initial=0))) + 1 if total > 0 else 1
    cls = compute_classification_metrics(y_true, y_pred, num_classes=num_classes)
    return {
        "loss": total_loss / max(1, total),
        "accuracy": cls["accuracy"],
        "recall_macro": cls["recall_macro"],
        "f1_macro": cls["f1_macro"],
        "balanced_acc": cls["balanced_acc"],
        "recall_pos": cls["recall_pos"],
        "f1_pos": cls["f1_pos"],
    }


def main() -> None:
    args = parse_args()
    set_seed(args.seed)

    npz = np.load(args.data_npz, allow_pickle=True)
    x = npz["X"].astype(np.float32)
    y = npz["y"].astype(np.int64)
    sample_ids = npz["sample_ids"]

    if args.max_samples > 0:
        x = x[: args.max_samples]
        y = y[: args.max_samples]
        sample_ids = sample_ids[: args.max_samples]

    if len(x) < 2:
        raise RuntimeError("Need at least 2 samples to split train/val/test.")

    lengths = compute_lengths(x)
    input_size = x.shape[-1]
    num_classes = int(np.max(y)) + 1

    train_idx, val_idx, test_idx = stratified_split_indices(y, args.val_ratio, args.test_ratio, args.seed)

    if args.device == "cuda":
        device = torch.device("cuda")
    elif args.device == "cpu":
        device = torch.device("cpu")
    else:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cuda":
        torch.backends.cudnn.benchmark = True

    use_amp = device.type == "cuda" and args.amp in {"auto", "on"}
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    train_loader = make_loader(
        x=x,
        lengths=lengths,
        y=y,
        indices=train_idx,
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.num_workers,
        pin_memory=args.pin_memory,
        prefetch_factor=args.prefetch_factor,
    )
    val_loader = make_loader(
        x=x,
        lengths=lengths,
        y=y,
        indices=val_idx,
        batch_size=args.batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=args.pin_memory,
        prefetch_factor=args.prefetch_factor,
    )
    test_loader = None
    if len(test_idx) > 0:
        test_loader = make_loader(
            x=x,
            lengths=lengths,
            y=y,
            indices=test_idx,
            batch_size=args.batch_size,
            shuffle=False,
            num_workers=args.num_workers,
            pin_memory=args.pin_memory,
            prefetch_factor=args.prefetch_factor,
        )

    model = EDRNSequenceClassifier(
        input_size=input_size,
        hidden_size=args.hidden_size,
        num_substates=args.num_substates,
        num_classes=num_classes,
        dropout=args.dropout,
        disable_input_gate=args.disable_input_gate,
        disable_forget_gate=args.disable_forget_gate,
        disable_output_gate=args.disable_output_gate,
        disable_tanh_gate=args.disable_tanh_gate,
    ).to(device)

    if args.class_weight == "auto":
        cls_counts = np.bincount(y[train_idx], minlength=num_classes).astype(np.float32)
        cls_counts = np.clip(cls_counts, 1.0, None)
        weights = (cls_counts.sum() / (num_classes * cls_counts)).astype(np.float32)
        class_weights = torch.tensor(weights, dtype=torch.float32, device=device)
        criterion = nn.CrossEntropyLoss(weight=class_weights)
        print(f"class_weights={weights.tolist()}")
    else:
        criterion = nn.CrossEntropyLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    best_path = args.out_dir / "best.pt"
    summary_csv_path = args.out_dir / "summary.csv"

    best_val_loss = float("inf")
    best_val_f1_pos = -1.0
    no_improve_epochs = 0
    history: list[dict[str, float]] = []

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        y_true_train: list[np.ndarray] = []
        y_pred_train: list[np.ndarray] = []
        total = 0

        if args.progress:
            train_iter = tqdm(
                train_loader,
                desc=f"Epoch {epoch}/{args.epochs}",
                unit="batch",
                leave=False,
            )
        else:
            train_iter = train_loader

        for x_b, lengths_b, y_b in train_iter:
            x_b = x_b.to(device)
            lengths_b = lengths_b.to(device)
            y_b = y_b.to(device)

            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
                logits = model(x_b, lengths_b)
                loss = criterion(logits, y_b)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()

            preds = logits.argmax(dim=1)
            total_loss += float(loss.item()) * y_b.size(0)
            y_true_train.append(y_b.detach().cpu().numpy())
            y_pred_train.append(preds.detach().cpu().numpy())
            total += y_b.size(0)
            if args.progress:
                train_iter.set_postfix(loss=f"{loss.item():.4f}")

        train_loss = total_loss / max(1, total)
        y_true_np = np.concatenate(y_true_train) if y_true_train else np.array([], dtype=np.int64)
        y_pred_np = np.concatenate(y_pred_train) if y_pred_train else np.array([], dtype=np.int64)
        train_cls = compute_classification_metrics(y_true_np, y_pred_np, num_classes=num_classes)
        val_metrics = evaluate(model, val_loader, criterion, device, use_amp=use_amp)

        row = {
            "epoch": epoch,
            "val_loss": val_metrics["loss"],
            "val_acc": val_metrics["accuracy"],
            "val_recall": val_metrics["recall_macro"],
            "val_f1": val_metrics["f1_macro"],
            "val_bal_acc": val_metrics["balanced_acc"],
            "val_recall_pos": val_metrics["recall_pos"],
            "val_f1_pos": val_metrics["f1_pos"],
        }
        history.append(row)
        if args.print_each_epoch:
            print(
                f"epoch={epoch:03d} "
                f"train_loss={train_loss:.4f} train_acc={train_cls['accuracy']:.4f} train_recall={train_cls['recall_macro']:.4f} train_f1={train_cls['f1_macro']:.4f} "
                f"val_loss={row['val_loss']:.4f} val_acc={row['val_acc']:.4f} val_recall={row['val_recall']:.4f} val_f1={row['val_f1']:.4f} "
                f"val_recall_pos={row['val_recall_pos']:.4f} val_f1_pos={row['val_f1_pos']:.4f}"
            )

        is_better = False
        if args.select_metric == "val_f1_pos":
            if row["val_f1_pos"] > (best_val_f1_pos + args.early_stop_min_delta):
                is_better = True
        else:
            if row["val_loss"] < (best_val_loss - args.early_stop_min_delta):
                is_better = True

        if is_better:
            no_improve_epochs = 0
            best_val_loss = row["val_loss"]
            best_val_f1_pos = row["val_f1_pos"]
            best_path = args.out_dir / f"best_{epoch}.pt"
            latest_best_path = args.out_dir / "best.pt"
            checkpoint = {
                "model_state_dict": model.state_dict(),
                "input_size": input_size,
                "hidden_size": args.hidden_size,
                "num_substates": args.num_substates,
                "num_classes": num_classes,
                "dropout": args.dropout,
                "disable_input_gate": args.disable_input_gate,
                "disable_forget_gate": args.disable_forget_gate,
                "disable_output_gate": args.disable_output_gate,
                "disable_tanh_gate": args.disable_tanh_gate,
                "best_val_loss": best_val_loss,
                "best_val_f1_pos": best_val_f1_pos,
                "best_epoch": epoch,
                "select_metric": args.select_metric,
                "feature_mode": args.feature_mode,
                "w2v_model_path": args.w2v_model_path,
                "data_npz": str(args.data_npz),
                "train_indices": train_idx.tolist(),
                "val_indices": val_idx.tolist(),
                "test_indices": test_idx.tolist(),
                "sample_ids": sample_ids.tolist(),
            }
            best_path.parent.mkdir(parents=True, exist_ok=True)
            torch.save(checkpoint, best_path)
            torch.save(checkpoint, latest_best_path)
        else:
            no_improve_epochs += 1

        if args.early_stop_patience > 0 and no_improve_epochs >= args.early_stop_patience:
            print(
                f"early_stop_triggered epoch={epoch} "
                f"patience={args.early_stop_patience} metric={args.select_metric}"
            )
            break

    if history:
        best_row = min(history, key=lambda r: r["val_loss"]) if args.select_metric == "val_loss" else max(history, key=lambda r: r["val_f1_pos"])
        final_row = history[-1]
        test_summary: dict[str, float] = {}
        if test_loader is not None:
            best_ckpt = torch.load(args.out_dir / "best.pt", map_location=device)
            model.load_state_dict(best_ckpt["model_state_dict"])
            test_metrics = evaluate(model, test_loader, criterion, device, use_amp=use_amp)
            test_summary = {
                "test_loss": test_metrics["loss"],
                "test_acc": test_metrics["accuracy"],
                "test_recall": test_metrics["recall_macro"],
                "test_f1": test_metrics["f1_macro"],
                "test_recall_pos": test_metrics["recall_pos"],
                "test_f1_pos": test_metrics["f1_pos"],
            }
        summary = {
            "epochs": args.epochs,
            "select_metric": args.select_metric,
            "val_ratio": args.val_ratio,
            "test_ratio": args.test_ratio,
            "train_ratio": 1.0 - args.val_ratio - args.test_ratio,
            "best_epoch": best_row["epoch"],
            "best_val_loss": best_row["val_loss"],
            "best_val_acc": best_row["val_acc"],
            "best_val_recall": best_row["val_recall"],
            "best_val_f1": best_row["val_f1"],
            "best_val_recall_pos": best_row["val_recall_pos"],
            "best_val_f1_pos": best_row["val_f1_pos"],
            "final_epoch": final_row["epoch"],
            "final_val_loss": final_row["val_loss"],
            "final_val_acc": final_row["val_acc"],
            "final_val_recall": final_row["val_recall"],
            "final_val_f1": final_row["val_f1"],
            "final_val_recall_pos": final_row["val_recall_pos"],
            "final_val_f1_pos": final_row["val_f1_pos"],
        }
        summary.update(test_summary)
        with summary_csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(summary.keys()))
            writer.writeheader()
            writer.writerow(summary)

        print(
            f"TRAIN SUMMARY epochs={args.epochs} "
            f"best_epoch={summary['best_epoch']} best_val_loss={summary['best_val_loss']:.4f} best_val_acc={summary['best_val_acc']:.4f} "
            f"best_val_recall={summary['best_val_recall']:.4f} best_val_f1={summary['best_val_f1']:.4f} "
            f"best_val_recall_pos={summary['best_val_recall_pos']:.4f} best_val_f1_pos={summary['best_val_f1_pos']:.4f}"
        )
        if test_summary:
            print(
                f"TEST SUMMARY test_loss={summary['test_loss']:.4f} test_acc={summary['test_acc']:.4f} "
                f"test_recall={summary['test_recall']:.4f} test_f1={summary['test_f1']:.4f} "
                f"test_recall_pos={summary['test_recall_pos']:.4f} test_f1_pos={summary['test_f1_pos']:.4f}"
            )

    print(f"saved_best={best_path}")
    print(f"saved_summary_csv={summary_csv_path}")


if __name__ == "__main__":
    main()
