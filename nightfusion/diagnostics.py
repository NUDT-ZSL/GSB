from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .io_utils import load_json, save_json


def build_diagnostics(
    registration: Dict[str, Any],
    region_result: Dict[str, Any],
    fusion_summary: Dict[str, Any],
) -> Dict[str, Any]:
    frame_items: List[Dict[str, Any]] = []
    for frame in registration["frames"]:
        frame_items.append(
            {
                "frame_id": frame["frame_id"],
                "homography": frame["homography"],
                "inlier_count": frame["inlier_count"],
                "candidate_matches": frame["candidate_match_count"],
                "overlap_residual": frame["overlap_residual"],
                "weight_share": frame.get("weight_share", 0.0),
                "effective_pixels": frame.get("effective_pixels", 0),
                "eligible": frame.get("eligible", False),
                "registration_suspicious": frame.get("registration_suspicious", False),
                "truth_homography_error": frame.get("truth_homography_error"),
            }
        )
    regions = []
    for region in region_result["regions"]:
        regions.append(
            {
                "region_id": region["id"],
                "bbox": region["bbox"],
                "visibility_level": region["visibility_level"],
                "conclusion": region["conclusion"],
                "local_contrast": region["local_contrast"],
                "effective_snr": region["effective_snr"],
                "ghost_confidence_mean": region["ghost_confidence_mean"],
                "ghost_confidence_p95": region["ghost_confidence_p95"],
                "ghost_cause_hint": region.get("ghost_cause_hint", "none"),
                "halo_ids": region["halo_ids"],
                "frame_weight_share": region["frame_weight_share"],
                "issues": region["issues"],
                "recomputed": region.get("recomputed", True),
            }
        )
    return {
        "frames": frame_items,
        "regions": regions,
        "fusion": fusion_summary,
        "region_level_counts": region_result["level_counts"],
        "nonconforming_region_ids": [item["id"] for item in region_result["nonconforming_regions"]],
        "instructions": {
            "frame_section": "Compare overlap residual with inlier count to separate registration error from scene change.",
            "region_query": "Use region_id to inspect per-frame weight shares and ghost confidence.",
        },
    }


def _json_cell(value: Any) -> str:
    return html.escape(json.dumps(value, ensure_ascii=False, indent=2))


def write_html_diagnostics(
    path: str | Path,
    diagnostics: Dict[str, Any],
    region_result: Dict[str, Any],
    title: str,
) -> None:
    frame_rows = []
    for frame in diagnostics["frames"]:
        h_text = _json_cell(frame["homography"])
        residual = frame["overlap_residual"]
        frame_rows.append(
            "<tr>"
            f"<td>{html.escape(str(frame['frame_id']))}</td>"
            f"<td>{frame['inlier_count']} / {frame['candidate_matches']}</td>"
            f"<td>{residual['mean_abs']:.4f} / {residual['p95']:.4f}</td>"
            f"<td>{frame['weight_share']:.4f}</td>"
            f"<td>{'SUSPECT' if frame['registration_suspicious'] else 'OK'}</td>"
            f"<td class='json'>{h_text}</td>"
            "</tr>"
        )
    region_rows = []
    for region in region_result["regions"]:
        region_rows.append(
            f"<tr data-region='{html.escape(str(region['id']))}'>"
            f"<td>{html.escape(str(region['id']))}</td>"
            f"<td>{html.escape(region['visibility_level'])}</td>"
            f"<td>{region['local_contrast']:.4f}</td>"
            f"<td>{region['effective_snr']:.3f}</td>"
            f"<td>{region['ghost_confidence_mean']:.3f}</td>"
            f"<td>{html.escape(region['conclusion_zh'])}</td>"
            f"<td>{html.escape(', '.join(region['halo_ids']) or '-')}</td>"
            "</tr>"
        )
    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 2rem; color: #14212b; background: #f4f7f8; }}
h1, h2 {{ margin-top: 1.6rem; }}
table {{ border-collapse: collapse; width: 100%; background: white; box-shadow: 0 1px 4px #b8c4ca55; }}
th, td {{ border: 1px solid #d9e2e6; padding: .45rem .55rem; text-align: left; vertical-align: top; font-size: .9rem; }}
th {{ background: #eaf0f2; }}
td.json {{ max-width: 34rem; white-space: pre-wrap; font-family: ui-monospace, monospace; font-size: .72rem; }}
.note {{ color: #4c5f69; }}
</style>
</head>
<body>
<h1>{html.escape(title)}</h1>
<p class="note">逐帧检查单应、内点与重叠残差；区域表给出可见性分级、拖影置信度、光晕与逐帧权重占比。</p>
<h2>逐帧诊断</h2>
<table>
<tr><th>Frame</th><th>Inliers / candidates</th><th>Residual mean / p95</th><th>Weight share</th><th>Registration</th><th>Homography (frame → reference)</th></tr>
{''.join(frame_rows)}
</table>
<h2>区域核验</h2>
<table>
<tr><th>Region</th><th>Level</th><th>Contrast</th><th>Effective SNR</th><th>Ghost mean</th><th>Conclusion</th><th>Halo</th></tr>
{''.join(region_rows)}
</table>
<h2>区域帧贡献</h2>
<pre id="weights">{html.escape(json.dumps({r['id']: r['frame_weight_share'] for r in region_result['regions']}, ensure_ascii=False, indent=2))}</pre>
</body>
</html>
"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")


def query_region(
    diagnostics: Dict[str, Any],
    region_id: str,
) -> Dict[str, Any]:
    for region in diagnostics["regions"]:
        if region["region_id"] == region_id:
            return {
                "frame_contributions": diagnostics["frames"],
                "region": region,
            }
    raise KeyError(f"Unknown region: {region_id}")
