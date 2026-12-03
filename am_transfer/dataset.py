"""需求 1：按打印批次读取图像/过程特征，对齐规范顺序，缺测批次内中位数补齐并标记，规范化。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import config as C
from .io_csv import read_csv_dicts, read_json, write_csv_rows, write_json


@dataclass
class Dataset:
    feature_names: list[str]
    sample_ids: list[str]
    layer_ids: list[str]
    batch_ids: list[str]
    equipment_states: list[str]
    powder_lots: list[str]
    splits: list[str]
    y: np.ndarray
    X_raw: np.ndarray          # 补齐后的原始物理量
    Xz: np.ndarray             # 用训练批次统计量规范化后的矩阵
    missing_mask: np.ndarray    # 原始缺测位置 True
    batch_index: dict[str, np.ndarray] = field(default_factory=dict)
    batch_meta: list[dict] = field(default_factory=list)
    scaler_mean: np.ndarray | None = None
    scaler_std: np.ndarray | None = None

    def batch_mask(self, batch_id: str) -> np.ndarray:
        return self.batch_index[batch_id]

    def batch_z(self, batch_id: str) -> np.ndarray:
        return self.Xz[self.batch_index[batch_id]]

    def batch_y(self, batch_id: str) -> np.ndarray:
        return self.y[self.batch_index[batch_id]]

    def batch_samples(self, batch_id: str) -> list[str]:
        idx = self.batch_index[batch_id]
        return [self.sample_ids[i] for i in idx]


def _parse_feature_file(path, feature_cols: list[str]) -> tuple[list[str], np.ndarray, np.ndarray]:
    rows = read_csv_dicts(path)
    ids: list[str] = []
    values = np.full((len(rows), len(feature_cols)), np.nan)
    for r, row in enumerate(rows):
        ids.append(row["sample_id"])
        for j, col in enumerate(feature_cols):
            raw = row.get(col, "")
            if raw is not None and str(raw).strip() != "":
                values[r, j] = float(raw)
    return ids, values, None


def load_raw_tables() -> tuple[list[dict], dict[str, dict]]:
    """读取 batch_meta 与每个批次的图像/过程/标注文件。"""
    meta_rows = read_csv_dicts(C.RAW_DIR / "batch_meta.csv")
    batches: dict[str, dict] = {}
    for meta in meta_rows:
        bid = meta["batch_id"]
        img_cols = [spec[0] for spec in C.IMAGE_FEATURES]
        proc_cols = [spec[0] for spec in C.PROCESS_FEATURES]
        img_ids, img_x, _ = _parse_feature_file(C.RAW_DIR / f"{bid}__image_features.csv", img_cols)
        proc_ids, proc_x, _ = _parse_feature_file(C.RAW_DIR / f"{bid}__process_features.csv", proc_cols)
        label_rows = read_csv_dicts(C.RAW_DIR / f"{bid}__labels.csv")

        label_map = {row["sample_id"]: row for row in label_rows}
        if img_ids != proc_ids:
            raise ValueError(f"批次 {bid} 图像与过程文件 sample_id 顺序/集合不一致")
        missing_labels = [sid for sid in img_ids if sid not in label_map]
        if missing_labels:
            raise ValueError(f"批次 {bid} 缺少标注: {missing_labels[:3]}")

        # 按规范特征顺序拼接：图像列在前、过程列在后，顺序全局对齐。
        x_raw = np.concatenate([img_x, proc_x], axis=1)
        y = np.array([int(label_map[sid]["y_defect"]) for sid in img_ids], dtype=int)
        splits = [label_map[sid].get("split", "") for sid in img_ids]
        layer_ids = [label_map[sid].get("layer_id", "") for sid in img_ids]

        batches[bid] = {
            "meta": meta,
            "sample_ids": img_ids,
            "layer_ids": layer_ids,
            "X_raw_nan": x_raw,
            "y": y,
            "splits": splits,
        }
    return meta_rows, batches


def build_dataset(*, persist: bool = True) -> Dataset:
    """完成需求 1 的全部处理并（可选）落盘规范化矩阵与补齐标记。"""
    C.ensure_dirs()
    meta_rows, batches = load_raw_tables()

    ordered_ids: list[str] = []
    ordered_layer: list[str] = []
    ordered_batch: list[str] = []
    ordered_equip: list[str] = []
    ordered_powder: list[str] = []
    ordered_split: list[str] = []
    ordered_y: list[int] = []
    raw_blocks: list[np.ndarray] = []
    missing_blocks: list[np.ndarray] = []
    batch_index: dict[str, np.ndarray] = {}

    for meta in meta_rows:
        bid = meta["batch_id"]
        block = batches[bid]
        n = len(block["sample_ids"])
        start = len(ordered_ids)
        ordered_ids.extend(block["sample_ids"])
        ordered_layer.extend(block["layer_ids"])
        ordered_batch.extend([bid] * n)
        ordered_equip.extend([meta["equipment_state"]] * n)
        ordered_powder.extend([meta["powder_lot"]] * n)
        ordered_split.extend(block["splits"])
        ordered_y.extend(block["y"].tolist())
        raw_blocks.append(block["X_raw_nan"])
        missing_blocks.append(np.isnan(block["X_raw_nan"]))
        batch_index[bid] = np.arange(start, start + n)

    X_nan = np.vstack(raw_blocks)
    missing_mask = np.vstack(missing_blocks)
    y = np.array(ordered_y, dtype=int)

    # 训练参考批次（SRC-T01/T02）的统计量：规范化与兜底中位数。
    ref_pos = np.concatenate([batch_index[b] for b in C.REFERENCE_BATCH_IDS])
    ref_raw = X_nan[ref_pos]
    with np.errstate(all="ignore"):
        ref_median = np.nanmedian(ref_raw, axis=0)
        ref_mean = np.nanmean(ref_raw, axis=0)
        ref_std = np.nanstd(ref_raw, axis=0)
    for j in range(C.N_FEATURES):
        if not np.isfinite(ref_median[j]):
            ref_median[j] = C.PHYS_MEAN[C.FEATURE_NAMES[j]]
        if not np.isfinite(ref_mean[j]):
            ref_mean[j] = C.PHYS_MEAN[C.FEATURE_NAMES[j]]
        if not np.isfinite(ref_std[j]) or ref_std[j] < 1e-9:
            ref_std[j] = C.PHYS_STD[C.FEATURE_NAMES[j]]

    X_filled = X_nan.copy()
    mark_rows: list[dict] = []
    report_rows: list[dict] = []

    for meta in meta_rows:
        bid = meta["batch_id"]
        pos = batch_index[bid]
        block = X_nan[pos]
        block_missing = missing_mask[pos]
        for j, name in enumerate(C.FEATURE_NAMES):
            col_missing = block_missing[:, j]
            n_miss = int(col_missing.sum())
            if n_miss:
                observed = block[~col_missing, j]
                if observed.size > 0:
                    fill_value = float(np.median(observed))
                    method = "batch_median"
                else:
                    fill_value = float(ref_median[j])
                    method = "reference_median_fallback"
                X_filled[pos[col_missing], j] = fill_value
                for local_i in np.where(col_missing)[0]:
                    global_i = int(pos[local_i])
                    mark_rows.append({
                        "sample_id": ordered_ids[global_i],
                        "batch_id": bid,
                        "feature": name,
                        "feature_cn": C.FEATURE_CN[name],
                        "missing": 1,
                        "imputed_value": round(fill_value, 6),
                        "fill_method": method,
                    })
            else:
                fill_value = ""
                method = "none"
            report_rows.append({
                "batch_id": bid,
                "equipment_state": meta["equipment_state"],
                "feature": name,
                "feature_cn": C.FEATURE_CN[name],
                "n_samples": len(pos),
                "n_missing": n_miss,
                "missing_rate": round(n_miss / len(pos), 5),
                "batch_median_raw": round(float(np.median(X_filled[pos, j])), 6),
                "fill_value": round(fill_value, 6) if fill_value != "" else "",
                "fill_method": method if n_miss else "no_missing",
            })

    Xz = (X_filled - ref_mean[None, :]) / ref_std[None, :]

    dataset = Dataset(
        feature_names=list(C.FEATURE_NAMES),
        sample_ids=ordered_ids,
        layer_ids=ordered_layer,
        batch_ids=ordered_batch,
        equipment_states=ordered_equip,
        powder_lots=ordered_powder,
        splits=ordered_split,
        y=y,
        X_raw=X_filled,
        Xz=Xz,
        missing_mask=missing_mask,
        batch_index=batch_index,
        batch_meta=meta_rows,
        scaler_mean=ref_mean,
        scaler_std=ref_std,
    )

    if persist:
        _persist_processed(dataset, mark_rows, report_rows)
    return dataset


def _persist_processed(ds: Dataset, mark_rows: list[dict], report_rows: list[dict]) -> None:
    C.ensure_dirs()
    write_json(C.PROCESSED_DIR / "feature_order.json", {
        "feature_order": ds.feature_names,
        "image_features": [s[0] for s in C.IMAGE_FEATURES],
        "process_features": [s[0] for s in C.PROCESS_FEATURES],
        "aligned": True,
    })
    write_json(C.PROCESSED_DIR / "scaler_params.json", {
        "reference_batches": C.REFERENCE_BATCH_IDS,
        "scaler": "zscore_fit_on_reference_train_batches",
        "mean": [round(float(v), 6) for v in ds.scaler_mean],
        "std": [round(float(v), 6) for v in ds.scaler_std],
        "median_fallback": [round(float(v), 6) for v in np.nan_to_num(
            np.array([C.PHYS_MEAN[n] for n in ds.feature_names]))],
    })
    write_csv_rows(C.TABLES_DIR / "missing_marks.csv",
                   ["sample_id", "batch_id", "feature", "feature_cn", "missing",
                    "imputed_value", "fill_method"], mark_rows)
    write_csv_rows(C.TABLES_DIR / "imputation_report.csv",
                    ["batch_id", "equipment_state", "feature", "feature_cn", "n_samples",
                     "n_missing", "missing_rate", "batch_median_raw", "fill_value", "fill_method"],
                    report_rows)

    header = ["sample_id", "batch_id", "layer_id", "equipment_state", "powder_lot",
              "split", "y_defect"] + ds.feature_names
    rows = []
    for i, sid in enumerate(ds.sample_ids):
        row = {
            "sample_id": sid,
            "batch_id": ds.batch_ids[i],
            "layer_id": ds.layer_ids[i],
            "equipment_state": ds.equipment_states[i],
            "powder_lot": ds.powder_lots[i],
            "split": ds.splits[i],
            "y_defect": int(ds.y[i]),
        }
        for j, name in enumerate(ds.feature_names):
            row[name] = round(float(ds.Xz[i, j]), 6)
        rows.append(row)
    write_csv_rows(C.PROCESSED_DIR / "normalized_features.csv", header, rows)

    for bid, pos in ds.batch_index.items():
        batch_header = ["sample_id", "layer_id", "split", "y_defect"] + ds.feature_names
        batch_rows = []
        for i in pos:
            row = {
                "sample_id": ds.sample_ids[i],
                "layer_id": ds.layer_ids[i],
                "split": ds.splits[i],
                "y_defect": int(ds.y[i]),
            }
            for j, name in enumerate(ds.feature_names):
                row[name] = round(float(ds.Xz[i, j]), 6)
            batch_rows.append(row)
        write_csv_rows(C.BY_BATCH_DIR / f"{bid}__normalized.csv", batch_header, batch_rows)


def load_normalized_matrix() -> tuple[list[str], list[dict]]:
    """供独立对照/回看模块直接读取已落盘的规范化矩阵。"""
    rows = read_csv_dicts(C.PROCESSED_DIR / "normalized_features.csv")
    order = read_json(C.PROCESSED_DIR / "feature_order.json")["feature_order"]
    return order, rows
