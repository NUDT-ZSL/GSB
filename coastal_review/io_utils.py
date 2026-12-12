"""Local input discovery, table reading and schema-tolerant merging."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .contracts import (
    InputBundle,
    canonical_cause,
    canonical_column_name,
    canonical_label,
    canonical_split,
    normalize_text,
)
from .timeutil import add_quarter_keys


TABLE_SUFFIXES = {".csv", ".tsv", ".txt", ".json", ".jsonl", ".ndjson", ".xlsx", ".xls"}


def discover_files(root: str | Path) -> list[Path]:
    root = Path(root)
    if root.is_file():
        return [root]
    if not root.exists():
        raise FileNotFoundError(f"输入目录不存在: {root}")
    files = [
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in TABLE_SUFFIXES
        and not any(part in {"__pycache__", ".git", "node_modules"} for part in path.parts)
    ]
    return sorted(files, key=lambda p: str(p).lower())


def read_table(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".csv", ".txt"}:
        return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if suffix == ".tsv":
        return pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if suffix in {".jsonl", ".ndjson"}:
        return pd.read_json(path, lines=True, dtype=False)
    if suffix == ".json":
        with path.open("r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        if isinstance(payload, list):
            return pd.DataFrame(payload)
        if isinstance(payload, dict):
            for key in ("records", "rows", "items", "data", "observations", "segments"):
                value = payload.get(key)
                if isinstance(value, list):
                    return pd.DataFrame(value)
        raise ValueError(f"JSON 顶层不是记录列表或含记录数组: {path}")
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(path, dtype=str)
    raise ValueError(f"不支持的表格类型: {path}")


def canonicalize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    renamed: dict[str, str] = {}
    used: set[str] = set()
    for column in df.columns:
        target = canonical_column_name(column)
        base = target
        suffix = 2
        while target in used:
            target = f"{base}_raw{suffix}"
            suffix += 1
        used.add(target)
        renamed[column] = target
    df = df.rename(columns=renamed)
    for column in list(df.columns):
        if df[column].dtype == object:
            df[column] = df[column].map(lambda value: value.strip() if isinstance(value, str) else value)
    return df


def is_numeric_like(series: pd.Series) -> bool:
    if series.empty:
        return False
    converted = pd.to_numeric(series.map(lambda x: "" if x is None else x), errors="coerce")
    non_empty = series.map(lambda x: x is not None and str(x).strip() not in {"", "nan", "None", "NA"})
    denominator = max(int(non_empty.sum()), 1)
    return float(converted.notna().sum()) / denominator >= 0.75


def coalesce_dataframes(left: pd.DataFrame, right: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Outer merge and coalesce same-name non-key columns."""
    left = left.copy()
    right = right.copy()
    overlap = [c for c in left.columns if c in right.columns and c not in keys]
    merged = left.merge(right, on=keys, how="outer", suffixes=("_left", "_right"), sort=False)
    for column in overlap:
        left_col = f"{column}_left"
        right_col = f"{column}_right"
        if left_col in merged and right_col in merged:
            merged[column] = merged[left_col].combine_first(merged[right_col])
            merged = merged.drop(columns=[left_col, right_col])
    return merged


def _pick_label_column(df: pd.DataFrame) -> str | None:
    def recognized_ratio(column: str) -> float:
        mapped = df[column].map(canonical_label)
        recognized = mapped.map(lambda value: bool(value) and not str(value).startswith("other:"))
        return float(recognized.mean()) if len(df) else 0.0

    if "label" in df.columns and recognized_ratio("label") >= 0.5:
        return "label"
    label_like_names = {
        "label", "labels", "label_raw", "label_code", "class", "classes", "category",
        "change_type", "change_label", "variation_type", "change_category",
        "truth_label", "ground_truth", "manual_label", "verified_type",
    }
    best_column: str | None = None
    best_ratio = 0.0
    for column in df.columns:
        if column == "segment_id":
            continue
        ratio = recognized_ratio(column)
        if ratio >= 0.6 and (column in label_like_names or ratio >= 0.9):
            if ratio > best_ratio or (ratio == best_ratio and column in label_like_names):
                best_column = column
                best_ratio = ratio
    return best_column


def _split_from_name(path: Path) -> str | None:
    name = normalize_text(path.name)
    if any(token in name for token in ("holdout", "held_out", "heldout", "test", "eval", "evaluation", "validation", "val", "dev", "留出", "测试", "验证", "评估", "验收", "考核")):
        return "holdout"
    if any(token in name for token in ("train", "training", "fit", "训练")):
        return "train"
    return None


def _label_frame_from_candidate(path: Path, raw_labels: pd.DataFrame) -> pd.DataFrame:
    label_col = _pick_label_column(raw_labels) or "label"
    frame = _normalize_id_frame(raw_labels[["segment_id", label_col]].copy())
    frame = frame.rename(columns={label_col: "label_raw"})
    frame["label_code"] = frame["label_raw"].map(canonical_label)
    if "split" in raw_labels.columns:
        split_lookup = raw_labels.set_index("segment_id")["split"].to_dict()
        frame["split_raw"] = frame["segment_id"].map(lambda sid: split_lookup.get(sid, ""))
        frame["split"] = frame["split_raw"].map(canonical_split)
    else:
        inferred = _split_from_name(path)
        frame["split_raw"] = inferred or ""
        frame["split"] = inferred
    return frame


def _table_score(path: Path, df: pd.DataFrame) -> tuple[int, dict[str, bool]]:
    text = str(path).lower()
    flags = {
        "segment": "segment_id" in df.columns,
        "quarter": any(c in df.columns for c in ("quarter_index", "quarter_label", "observation_date")),
        "label_col": _pick_label_column(df) is not None,
        "cause": "error_cause" in df.columns,
        "metadata": any(c in df.columns for c in ("segment_type", "shoreline_material", "region")),
        "numeric": sum(is_numeric_like(df[c]) for c in df.columns),
        "filename_label": any(token in text for token in ("label", "标签", "核定", "truth")),
        "filename_meta": any(token in text for token in ("metadata", "segment", "岸段", "类型", "材料")),
        "filename_obs": any(token in text for token in ("observation", "profile", "image", "metric", "观测", "剖面", "影像", "指标")),
    }
    score = sum([
        3 * flags["segment"], 4 * flags["label_col"], 2 * flags["cause"],
        2 * flags["metadata"], min(flags["numeric"], 20),
        2 * flags["filename_label"], 1 * flags["filename_meta"],
        1 * flags["filename_obs"] + min(flags["numeric"], 10),
    ])
    return score, flags


def _normalize_id_frame(df: pd.DataFrame) -> pd.DataFrame:
    if "segment_id" in df.columns:
        df["segment_id"] = df["segment_id"].astype(str).str.strip()
        df = df[df["segment_id"].ne("") & df["segment_id"].str.lower().ne("nan")]
    return df


def load_input_bundle(input_dir: str | Path, holdout_ids_file: str | Path | None = None) -> InputBundle:
    root = Path(input_dir)
    files = discover_files(root)
    if not files:
        raise FileNotFoundError(f"目录中没有可读取的表格文件: {root}")

    tables: list[tuple[Path, pd.DataFrame]] = []
    warnings: list[str] = []
    for path in files:
        try:
            df = canonicalize_dataframe(read_table(path))
            if not df.empty:
                tables.append((path, df))
        except Exception as exc:  # keep one bad optional file from killing a batch
            warnings.append(f"跳过无法读取的文件 {path}: {exc}")

    if not tables:
        raise ValueError(f"没有成功读取任何表格: {root}")

    scored = [(path, df, *_table_score(path, df)) for path, df in tables]
    label_candidates = [
        (path, df) for path, df, score, flags in scored
        if flags["segment"] and flags["label_col"]
    ]
    label_candidates.sort(key=lambda item: _table_score(item[0], item[1])[0], reverse=True)

    labels_df: pd.DataFrame | None = None
    cause_df: pd.DataFrame | None = None
    if label_candidates:
        label_frames = [_label_frame_from_candidate(path, raw_labels) for path, raw_labels in label_candidates]
        labels_df = pd.concat(label_frames, ignore_index=True)
        labels_df = labels_df.drop_duplicates("segment_id", keep="last")
        for path, raw_labels in label_candidates:
            cause_columns = [c for c in ("error_cause", "cause_family", "fusion_error_flag") if c in raw_labels.columns]
            if cause_columns:
                candidate = _normalize_id_frame(raw_labels[["segment_id", *cause_columns]].copy())
                if "error_cause" in candidate.columns:
                    candidate["cause_code"] = candidate["error_cause"].map(canonical_cause)
                if cause_df is None:
                    cause_df = candidate
                else:
                    cause_df = coalesce_dataframes(cause_df, candidate, ["segment_id"])
        if len(label_candidates) > 1:
            warnings.append("发现多个标签候选表，已按岸段编号合并训练/留出标签")

    # Separate cause/truth table, if present.
    for path, df, score, flags in scored:
        if "error_cause" in df.columns and "segment_id" in df.columns and (cause_df is None or path not in {p for p, _ in label_candidates}):
            candidate = _normalize_id_frame(df[["segment_id", "error_cause", *[c for c in ("cause_family", "fusion_error_flag") if c in df.columns]]].copy())
            candidate["cause_code"] = candidate["error_cause"].map(canonical_cause)
            if cause_df is None:
                cause_df = candidate
            else:
                cause_df = coalesce_dataframes(cause_df, candidate, ["segment_id"])

    metadata_parts: list[pd.DataFrame] = []
    observation_parts: list[pd.DataFrame] = []
    for path, df, score, flags in scored:
        if labels_df is not None and path == label_candidates[0][0]:
            # The label table may also contain metadata/cause columns.  Keep
            # its categorical columns for the metadata merge below.
            pass
        if flags["metadata"] and flags["segment"] and not flags["quarter"]:
            meta_cols = ["segment_id", *[c for c in ("segment_type", "shoreline_material", "region") if c in df.columns]]
            metadata_parts.append(_normalize_id_frame(df[meta_cols].drop_duplicates("segment_id")))
        numeric_feature_cols = [
            c for c in df.columns
            if c not in {"segment_id", "quarter_index", "quarter_label", "observation_date", "split", "label", "label_raw"}
            and is_numeric_like(df[c])
        ]
        has_temporal = flags["quarter"]
        has_segment = flags["segment"]
        if numeric_feature_cols and (has_temporal or (has_segment and not flags["label_col"])):
            part = df.copy()
            part = add_quarter_keys(part)
            if "segment_id" in part.columns:
                part = _normalize_id_frame(part)
            observation_parts.append(part)

    observations: pd.DataFrame | None = None
    if observation_parts:
        observation_parts.sort(key=lambda frame: sum(is_numeric_like(frame[c]) for c in frame.columns), reverse=True)
        observations = observation_parts[0]
        for part in observation_parts[1:]:
            keys: list[str] = []
            obs_temporal = (
                any(column in observations.columns for column in ("quarter_index", "quarter_label", "observation_date"))
                and observations["quarter_order"].notna().any()
            )
            part_temporal = (
                any(column in part.columns for column in ("quarter_index", "quarter_label", "observation_date"))
                and part["quarter_order"].notna().any()
            )
            if "segment_id" in observations.columns and "segment_id" in part.columns and obs_temporal and part_temporal:
                keys = ["segment_id", "quarter_order"]
            elif "quarter_order" in observations.columns and "quarter_order" in part.columns and part_temporal and "segment_id" not in part.columns:
                keys = ["quarter_order"]
            elif "segment_id" in observations.columns and "segment_id" in part.columns:
                keys = ["segment_id"]
            else:
                continue
            observations = coalesce_dataframes(observations, part, keys)
        if "segment_id" in observations.columns:
            observations = _normalize_id_frame(observations)
        observations = add_quarter_keys(observations)

    metadata: pd.DataFrame | None = None
    if metadata_parts:
        metadata = metadata_parts[0]
        for part in metadata_parts[1:]:
            metadata = coalesce_dataframes(metadata, part, ["segment_id"])
        metadata = metadata.drop_duplicates("segment_id")

    holdout_ids: list[str] = []
    train_ids: list[str] = []
    split_by_segment: dict[str, str] = {}
    if labels_df is not None:
        split_map = labels_df.dropna(subset=["split"]).drop_duplicates("segment_id").set_index("segment_id")["split"].to_dict()
        split_by_segment = {str(k): str(v) for k, v in split_map.items()}
        holdout_ids = [sid for sid, split in split_map.items() if split == "holdout"]
        train_ids = [sid for sid, split in split_map.items() if split == "train"]

    if holdout_ids_file is not None:
        path = Path(holdout_ids_file)
        if path.exists():
            text = path.read_text(encoding="utf-8-sig")
            explicit = [line.strip().split(",")[0].strip() for line in text.splitlines() if line.strip() and not line.lower().startswith("segment")]
            holdout_ids = explicit
            split_by_segment.update({sid: "holdout" for sid in explicit})

    return InputBundle(
        observations=observations,
        metadata=metadata,
        labels=labels_df,
        cause_truth=cause_df,
        holdout_ids=holdout_ids,
        train_ids=train_ids,
        split_by_segment=split_by_segment,
        input_files=[str(p) for p in files],
        warnings=warnings,
    )
