"""按可信度降序生成候选复核清单，并标注矛盾类别与历史确认来源。"""
from __future__ import annotations

from typing import Any

from .paths import write_csv

REVIEW_FIELDS = [
    "rank",
    "segment_id",
    "batch_id",
    "label",
    "label_zh",
    "confidence",
    "confidence_band",
    "decision_rule_id",
    "start_frame",
    "end_frame",
    "start_time_s",
    "end_time_s",
    "duration_s",
    "freq_channel_range",
    "center_freq_mhz",
    "bandwidth_mhz",
    "best_astro_ref",
    "best_rfi_ref",
    "astro_shape_score",
    "rfi_score",
    "pointing_pass",
    "has_contradiction",
    "contradiction_types",
    "contradiction_categories",
    "unresolved_contradiction",
    "verdict_source",
    "from_history",
    "inherited_from",
    "evidence_count",
]


def build_review_rows(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(segments, key=lambda s: (-float(s["classification"]["confidence"]), s["segment_id"]))
    rows: list[dict[str, Any]] = []
    for rank, seg in enumerate(ordered, start=1):
        cls = seg["classification"]
        vals = seg["features"]["values"]
        contradictions = cls.get("contradictions", [])
        pointing = seg["features"].get("pointing", {})
        rows.append(
            {
                "rank": rank,
                "segment_id": seg["segment_id"],
                "batch_id": seg["batch_id"],
                "label": cls["label"],
                "label_zh": cls["label_zh"],
                "confidence": cls["confidence"],
                "confidence_band": cls["confidence_band"],
                "decision_rule_id": cls["decision_rule_id"],
                "start_frame": seg["t0"],
                "end_frame": seg["t1"],
                "start_time_s": vals.get("start_time_s", seg.get("start_time_s", "")),
                "end_time_s": vals.get("end_time_s", seg.get("end_time_s", "")),
                "duration_s": vals["duration_s"],
                "freq_channel_range": f"{seg['f0']}-{seg['f1']}",
                "center_freq_mhz": vals["center_freq_mhz"],
                "bandwidth_mhz": vals["bandwidth_mhz"],
                "best_astro_ref": cls["scores"]["best_astro_ref"],
                "best_rfi_ref": cls["scores"]["best_rfi_ref"],
                "astro_shape_score": cls["scores"]["astro_shape_similarity"],
                "rfi_score": cls["scores"]["rfi_similarity_total"],
                "pointing_pass": pointing.get("pointing_pass", ""),
                "has_contradiction": cls["has_contradiction"],
                "contradiction_types": ";".join(c["type"] for c in contradictions),
                "contradiction_categories": ";".join(c.get("category_zh", c["type"]) for c in contradictions),
                "unresolved_contradiction": cls["unresolved_contradiction"],
                "verdict_source": cls.get("verdict_source", "rule_engine"),
                "from_history": cls.get("from_history", False),
                "inherited_from": cls.get("inherited_from", ""),
                "evidence_count": len(cls.get("evidence", [])),
            }
        )
    return rows


def write_review_csv(path: str, rows: list[dict[str, Any]]) -> None:
    write_csv(path, rows, REVIEW_FIELDS)


def render_review_markdown(rows: list[dict[str, Any]], batch_id: str, config_version: str) -> str:
    n_astro = sum(1 for r in rows if r["label"] == "astro")
    n_rfi = len(rows) - n_astro
    n_contradiction = sum(1 for r in rows if r["has_contradiction"])
    n_unresolved = sum(1 for r in rows if r["unresolved_contradiction"])
    n_history = sum(1 for r in rows if r["from_history"])
    lines = [
        f"# 候选复核清单 — {batch_id}",
        "",
        f"- 判定配置版本: `{config_version}`",
        f"- 片段总数: {len(rows)}（天体信号 {n_astro}，射频干扰 {n_rfi}）",
        f"- 含特征矛盾片段: {n_contradiction}（其中未消解、建议优先高分辨率复核: {n_unresolved}）",
        f"- 来自历史确认沿用: {n_history}",
        "- 排序规则: 按判定可信度 `confidence` 降序；`矛盾` 列标出互相竞争的特征分量类别。",
        "",
        "| 排名 | 片段ID | 判定 | 可信度 | 时段(s) | 中心频率(MHz) | 带宽(MHz) | 通道 | 最佳天体/干扰参考 | 矛盾 | 历史 |",
        "|---:|---|---|---:|---|---:|---:|---|---|---|---|",
    ]
    for r in rows:
        if r["has_contradiction"]:
            mark = "⚠ " + r["contradiction_categories"]
            if r["unresolved_contradiction"]:
                mark += "（未消解）"
        else:
            mark = ""
        history = "是" if r["from_history"] else ""
        label_cell = f"{r['label_zh']} (`{r['label']}`)"
        lines.append(
            f"| {r['rank']} | `{r['segment_id']}` | {label_cell} | {r['confidence']:.3f} | "
            f"{r['start_time_s']}–{r['end_time_s']} | {r['center_freq_mhz']:.1f} | {r['bandwidth_mhz']:.1f} | "
            f"{r['freq_channel_range']} | {r['best_astro_ref']} / {r['best_rfi_ref']} | {mark} | {history} |"
        )

    contradiction_rows = [r for r in rows if r["has_contradiction"]]
    if contradiction_rows:
        lines.extend(["", "## 矛盾片段逐条说明", ""])
        for r in contradiction_rows:
            lines.append(f"### 排名 {r['rank']} `{r['segment_id']}` — {r['label_zh']}（可信度 {r['confidence']:.3f}）")
            lines.append("")
            lines.append(f"- 矛盾类别: {r['contradiction_categories']}")
            lines.append(f"- 矛盾类型: `{r['contradiction_types']}`")
            lines.append(
                f"- 形态分: 天体形状 {r['astro_shape_score']:.3f} / 干扰总分 {r['rfi_score']:.3f}；"
                f"指向门限通过: {r['pointing_pass']}"
            )
            lines.append(f"- 消解状态: {'已由签名规则/强相似度消解' if not r['unresolved_contradiction'] else '未消解，建议优先送高分辨率复核'}")
            if r["from_history"]:
                lines.append(f"- 结论来源: 历史确认沿用 `{r['inherited_from']}`")
            lines.append("")

    lines.extend(
        [
            "## 复核建议",
            "",
            "1. 优先处理 `未消解` 矛盾片段与可信度 < 0.70 的 `review` 带片段；",
            "2. 高置信度射频干扰可直接归档为设备干扰；高置信度天体信号可安排高分辨率复核；",
            "3. 每条片段的完整特征、相似度分量与证据条目见 `segments.json` 与 `segment_catalog/segments/`。",
            "",
        ]
    )
    return "\n".join(lines)
