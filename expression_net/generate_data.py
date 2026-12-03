"""Entry point: generate the deterministic synthetic paired dataset."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.synthetic import SyntheticExpressionDataset, save_dataset
from src.utils import ARTIFACT_DIR, ensure_dir, load_config


def main():
    parser = argparse.ArgumentParser(description="Synthetic emotion/expression data")
    parser.add_argument("--config", default="default")
    args = parser.parse_args()

    cfg = load_config(args.config)
    out_dir = ensure_dir(os.path.join(ARTIFACT_DIR, "data"))
    dataset = SyntheticExpressionDataset(cfg).build()
    summary = save_dataset(dataset, out_dir)

    print("[generate_data] config      : %s (%s + %s)"
          % (cfg["name"], cfg["normalization"], cfg["activation"]))
    print("[generate_data] seed        : %d" % cfg["seed"])
    print("[generate_data] train/val/extreme: %d/%d/%d"
          % (summary["train_count"], summary["val_count"], summary["extreme_count"]))
    print("[generate_data] feature range: [%.4f, %.4f]"
          % (summary["feature_global_min"], summary["feature_global_max"]))
    print("[generate_data] target range : [%.4f, %.4f]"
          % (summary["target_global_min"], summary["target_global_max"]))
    print("[generate_data] wrote       : %s" % os.path.join(out_dir, "dataset.npz"))


if __name__ == "__main__":
    main()
