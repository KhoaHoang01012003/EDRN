from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot accuracy/recall/F1/loss curves for swept EDRN (M,N) runs."
    )
    parser.add_argument("--results-csv", type=Path, default=Path("runs/mn_sweep/mn_sweep_results.csv"))
    parser.add_argument("--out-path", type=Path, default=Path("runs/mn_sweep/mn_sweep_plot.png"))
    parser.add_argument("--accuracy-col", type=str, default="best_val_acc")
    parser.add_argument("--recall-col", type=str, default="best_val_recall")
    parser.add_argument("--f1-col", type=str, default="best_val_f1")
    parser.add_argument("--loss-col", type=str, default="best_val_loss")
    parser.add_argument("--title", type=str, default="Impact of Different (M, N) Values on EDRN")
    return parser.parse_args()


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    if not rows:
        raise RuntimeError(f"No rows found in {path}")
    return rows


def floats(rows: list[dict[str, str]], key: str) -> list[float]:
    return [float(row[key]) for row in rows]


def main() -> None:
    args = parse_args()
    rows = load_rows(args.results_csv)
    labels = [row["label"] for row in rows]

    acc = floats(rows, args.accuracy_col)
    recall = floats(rows, args.recall_col)
    f1 = floats(rows, args.f1_col)
    loss = floats(rows, args.loss_col)

    plt.style.use("default")
    fig, axes = plt.subplots(1, 2, figsize=(12, 6))
    x = list(range(len(labels)))

    axes[0].plot(x, acc, label="accuracy", linewidth=1.6)
    axes[0].plot(x, recall, label="recall", linewidth=1.2)
    axes[0].plot(x, f1, label="F1", linewidth=1.2)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(labels, rotation=0)
    axes[0].set_xlabel("(M,N)")
    axes[0].set_title("(a) accuracy, recall and F1")
    axes[0].legend(frameon=True)
    axes[0].grid(alpha=0.2)

    axes[1].plot(x, loss, label="loss", linewidth=1.2)
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(labels, rotation=0)
    axes[1].set_xlabel("(M,N)")
    axes[1].set_title("(b) loss")
    axes[1].legend(frameon=True)
    axes[1].grid(alpha=0.2)

    fig.suptitle(args.title)
    fig.tight_layout()

    args.out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.out_path, dpi=200, bbox_inches="tight")
    print(f"saved_plot={args.out_path}")


if __name__ == "__main__":
    main()
