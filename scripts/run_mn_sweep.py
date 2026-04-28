from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from pathlib import Path


DEFAULT_PAIRS = "2:77,3:59,4:48,6:35,7:31,8:28,9:25,10:23"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sweep EDRN paper parameters (M, N) and aggregate summary metrics."
    )
    parser.add_argument("--pairs", type=str, default=DEFAULT_PAIRS)
    parser.add_argument("--data-npz", type=Path, default=Path("data/processed/sequences_w2v.npz"))
    parser.add_argument("--base-out-dir", type=Path, default=Path("runs/mn_sweep"))
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--dropout", type=float, default=0.2)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-2)
    parser.add_argument("--val-ratio", type=float, default=0.2)
    parser.add_argument("--test-ratio", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-samples", type=int, default=0)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--class-weight", type=str, default="auto", choices=["auto", "none"])
    parser.add_argument("--select-metric", type=str, default="val_f1_pos", choices=["val_loss", "val_f1_pos"])
    parser.add_argument("--feature-mode", type=str, default="")
    parser.add_argument("--w2v-model-path", type=str, default="")
    parser.add_argument("--progress", action="store_true")
    parser.add_argument("--print-each-epoch", action="store_true")
    parser.add_argument("--overwrite", action="store_true", help="Retrain runs even if summary.csv already exists.")
    return parser.parse_args()


def parse_pairs(raw: str) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        left, right = item.split(":", maxsplit=1)
        m = int(left.strip())
        n = int(right.strip())
        pairs.append((m, n))
    if not pairs:
        raise ValueError("No valid (M,N) pairs were provided.")
    return pairs


def read_summary(path: Path) -> dict[str, str]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        row = next(reader, None)
    if row is None:
        raise RuntimeError(f"Summary file is empty: {path}")
    return row


def build_train_command(args: argparse.Namespace, run_dir: Path, m: int, n: int) -> list[str]:
    cmd = [
        sys.executable,
        "train_edrn.py",
        "--data-npz",
        str(args.data_npz),
        "--out-dir",
        str(run_dir),
        "--epochs",
        str(args.epochs),
        "--batch-size",
        str(args.batch_size),
        "--hidden-size",
        str(n),
        "--num-substates",
        str(m),
        "--dropout",
        str(args.dropout),
        "--lr",
        str(args.lr),
        "--weight-decay",
        str(args.weight_decay),
        "--val-ratio",
        str(args.val_ratio),
        "--test-ratio",
        str(args.test_ratio),
        "--seed",
        str(args.seed),
        "--num-workers",
        str(args.num_workers),
        "--device",
        str(args.device),
        "--class-weight",
        str(args.class_weight),
        "--select-metric",
        str(args.select_metric),
        "--feature-mode",
        str(args.feature_mode),
        "--w2v-model-path",
        str(args.w2v_model_path),
    ]
    if args.max_samples > 0:
        cmd.extend(["--max-samples", str(args.max_samples)])
    if args.progress:
        cmd.append("--progress")
    if args.print_each_epoch:
        cmd.append("--print-each-epoch")
    return cmd


def main() -> None:
    args = parse_args()
    pairs = parse_pairs(args.pairs)

    args.base_out_dir.mkdir(parents=True, exist_ok=True)
    aggregate_path = args.base_out_dir / "mn_sweep_results.csv"

    aggregate_rows: list[dict[str, str]] = []
    repo_root = Path(__file__).resolve().parents[1]
    for m, n in pairs:
        run_name = f"m{m}_n{n}"
        run_dir = args.base_out_dir / run_name
        summary_path = run_dir / "summary.csv"
        best_ckpt_path = run_dir / "best.pt"

        if summary_path.exists() and not args.overwrite:
            print(f"[skip] (M,N)=({m},{n}) summary exists: {summary_path}")
        else:
            print(f"[run ] (M,N)=({m},{n}) -> {run_dir}")
            cmd = build_train_command(args, run_dir, m, n)
            subprocess.run(cmd, check=True, cwd=repo_root)

        summary = read_summary(summary_path)
        row = {
            "M": str(m),
            "N": str(n),
            "label": f"({m},{n})",
            "run_dir": str(run_dir),
            "best_ckpt": str(best_ckpt_path),
        }
        row.update(summary)
        aggregate_rows.append(row)

    fieldnames: list[str] = []
    for row in aggregate_rows:
        for key in row.keys():
            if key not in fieldnames:
                fieldnames.append(key)

    with aggregate_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(aggregate_rows)

    print(f"saved_results={aggregate_path}")


if __name__ == "__main__":
    main()
