"""合并诊断视图导出：逐帧场序/运动量/方式/残留/锯齿 CSV + 自包含 HTML + 对照图。"""
from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import Any

import numpy as np

from .common import (
    dump_json, load_json, read_csv, resolve, write_csv, write_png,
    draw_rectangle, gray_to_rgb, contact_sheet,
)
from .quality import Region


def build_compare_triplet(marker_recon: np.ndarray, recon: np.ndarray,
                          deint: np.ndarray, marker_regions: list[Region],
                          deint_regions: list[Region]) -> np.ndarray:
    """生成 标记基线 | 裁定重建 | 去交错 三联 RGB 对照图（行区框坐标对应实际像素）。"""
    panels = []
    m = gray_to_rgb(marker_recon)
    r = gray_to_rgb(recon)
    d = gray_to_rgb(deint)
    for reg in marker_regions:
        m = draw_rectangle(m, reg.row_start, reg.row_end, 0, m.shape[1],
                           (255, 176, 0), thickness=1)
    for reg in deint_regions:
        d = draw_rectangle(d, reg.row_start, reg.row_end, 0, d.shape[1],
                           (255, 70, 70), thickness=1)
    gap = 4
    h, w = m.shape[:2]
    trip = np.full((h + 2 * gap, 3 * w + 4 * gap, 3), 24, dtype=np.uint8)
    x = gap
    for panel in (m, r, d):
        trip[gap:gap + h, x:x + w] = panel
        x += w + gap
    return trip


def _img_data_uri(path: Path) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def build_diagnostic_view(root: Path | str, cfg: dict[str, Any],
                          round_rel: str | None = None) -> dict[str, Any]:
    root = Path(root)
    # 诊断视图默认基于首轮修复产物：保留注入错误标记段的“标记 vs 裁定”争议现场；
    # 修订后的局部/全量对照结论由 compare 报告单独承载。
    round_rel = round_rel or cfg["output"]["round1_dir"]
    round_dir = resolve(root, round_rel)
    reports_dir = resolve(root, cfg["output"]["reports_dir"])
    reports_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_json(root / cfg["data"]["manifest"])

    cmp_path = resolve(root, cfg["output"]["compare_dir"]) / "comparison_report.json"
    cmp_banner = ""
    if cmp_path.exists():
        cmp = load_json(cmp_path)
        if cmp["consistent"]:
            cmp_banner = (f'<div class="cmpok">场序标记修订后：局部增量重算与全量重算 '
                          f'{cmp["total_frames"]} 帧逐帧一致，首个分歧帧号：无。'
                          f'详见 outputs/compare/comparison_report.md</div>')
        else:
            cmp_banner = (f'<div class="cmpbad">修订对照发现分歧：'
                          f'{cmp["first_divergence_clip"]}#frame{cmp["first_divergence_frame"]}'
                          f'（归因 {cmp["first_divergence_cause"]}）</div>')

    all_rows: list[dict[str, Any]] = []
    over_rows: list[dict[str, Any]] = []
    clip_blocks: list[str] = []
    for meta in manifest["clips"]:
        cid = meta["clip_id"]
        rows = read_csv(round_dir / cid / "diagnostic_rows.csv")
        all_rows.extend(rows)
        qrows = {int(r["frame"]): r for r in read_csv(round_dir / cid / "quality_table.csv")}
        for r in rows:
            fr = int(r["frame"])
            q = qrows[fr]
            if int(r["over_threshold"]) == 1:
                over_rows.append({
                    "clip_id": cid, "title": meta["title"], "frame": fr,
                    "decided_field_order": r["decided_field_order"],
                    "deinterlace_method": r["deinterlace_method"],
                    "motion_est_recon_px": r["motion_est_recon_px"],
                    "comb_residual_deint": r["comb_residual_deint"],
                    "jag_ratio_deint": r["jag_ratio_deint"],
                    "jaggy_regions": r["jaggy_region_ranges_0based"],
                    "region_detail_json": q["jaggy_regions_json"],
                })
        clip_blocks.append(_render_clip_html(root, cfg, round_dir, reports_dir, meta, rows))

    fields = ["clip_id", "title", "sample_role", "frame", "decided_field_order",
              "order_confidence", "residual_odd_first", "residual_even_first",
              "declared_marker", "marker_vs_decision", "motion_est_recon_px",
              "motion_gt_recon_px", "motion_threshold_recon_px", "threshold_comparison",
              "deinterlace_method", "comb_residual_deint", "jag_ratio_deint",
              "over_threshold", "jaggy_region_ranges_0based", "jaggy_regions_json",
              "marker_baseline_region_ranges", "scratch_feature_hint_rows",
              "scratch_track_recon_row_0based"]
    diag_csv = reports_dir / "diagnostic_view.csv"
    write_csv(diag_csv, all_rows, fieldnames=fields)
    write_csv(reports_dir / "over_threshold_frames.csv", over_rows)

    html_doc = _render_html(cfg, manifest, all_rows, over_rows, clip_blocks, round_rel,
                            cmp_banner)
    (reports_dir / "diagnostic_view.html").write_text(html_doc, encoding="utf-8")

    summary = {
        "diagnostic_csv": str(cfg["output"]["reports_dir"]) + "/diagnostic_view.csv",
        "diagnostic_html": str(cfg["output"]["reports_dir"]) + "/diagnostic_view.html",
        "overview_png": str(cfg["output"]["reports_dir"]) + "/diagnostic_overview.png",
        "total_frame_rows": len(all_rows),
        "over_threshold_frames": len(over_rows),
        "round": round_rel,
    }
    dump_json(summary, reports_dir / "diagnostic_summary.json")
    return summary


def build_overview_from_frames(root: Path, cfg: dict[str, Any], round_dir: Path,
                               reports_dir: Path, manifest: dict[str, Any]) -> Path:
    from .common import contact_sheet

    sheets = []
    for meta in manifest["clips"]:
        cid = meta["clip_id"]
        deint = np.load(round_dir / cid / "deinterlaced.npy", allow_pickle=False)
        qrows = {int(r["frame"]): r for r in read_csv(round_dir / cid / "quality_table.csv")}
        tiles = []
        for i in range(meta["n_frames"]):
            regs = [Region(
                region_id="", row_start=int(r["row_start_0based"]),
                row_end=int(r["row_end_exclusive_0based"]),
                row_first_1based=int(r["row_first_line_1based"]),
                row_last_1based=int(r["row_last_line_1based"]),
                score_max=0.0, score_mean=0.0, center_row=0.0)
                for r in __import__("json").loads(qrows[i]["jaggy_regions_json"])]
            tile = gray_to_rgb(deint[i])
            for reg in regs:
                tile = draw_rectangle(tile, reg.row_start, reg.row_end, 0,
                                      tile.shape[1], (255, 70, 70), thickness=1)
            tiles.append(tile)
        sheets.append(contact_sheet(tiles, cols=4, gap=2))
    width = max(s.shape[1] for s in sheets) + 16
    total_h = sum(s.shape[0] for s in sheets) + 8 * (len(sheets) + 1)
    overview = np.full((total_h, width, 3), 255, dtype=np.uint8)
    y = 8
    for s in sheets:
        overview[y:y + s.shape[0], 8:8 + s.shape[1]] = s
        y += s.shape[0] + 8
    out = reports_dir / "diagnostic_overview.png"
    write_png(out, overview)
    return out


def _render_clip_html(root: Path, cfg: dict[str, Any], round_dir: Path,
                       reports_dir: Path, meta: dict[str, Any],
                       rows: list[dict[str, str]]) -> str:
    cid = meta["clip_id"]
    contact = round_dir / cid / f"contact_{cid}.png"
    contact_uri = _img_data_uri(contact) if contact.exists() else ""

    compare_imgs = []
    ann = round_dir / cid / "annotated"
    if ann.exists():
        for p in sorted(ann.glob("*_compare.png")):
            compare_imgs.append(
                f'<figure><img src="{_img_data_uri(p)}" alt="{html.escape(p.name)}"/>'
                f'<figcaption>{html.escape(p.name)}</figcaption></figure>')

    over = [r for r in rows if int(r["over_threshold"]) == 1]
    over_txt = "、".join(f"frame {r['frame']}（{r['jaggy_region_ranges_0based'] or '行区见明细'}）"
                         for r in over) or "无"
    methods = {}
    for r in rows:
        methods[r["deinterlace_method"]] = methods.get(r["deinterlace_method"], 0) + 1
    method_txt = "、".join(f"{m}×{c}" for m, c in methods.items())

    table_rows = []
    for r in rows:
        cls = ' class="flag"' if int(r["over_threshold"]) == 1 else ""
        opp = ' <span class="opp">与标记相反</span>' if r["marker_vs_decision"] == "OPPOSITE" else ""
        table_rows.append(
            f"<tr{cls}><td>{r['frame']}</td><td>{html.escape(r['decided_field_order'])}{opp}</td>"
            f"<td>{r['order_confidence']}</td><td>{r['residual_odd_first']}</td>"
            f"<td>{r['residual_even_first']}</td><td>{html.escape(r['declared_marker'])}</td>"
            f"<td>{r['motion_est_recon_px']}</td><td>{r['threshold_comparison']}</td>"
            f"<td>{html.escape(r['deinterlace_method'])}</td>"
            f"<td>{r['comb_residual_deint']}</td><td>{r['jag_ratio_deint']}</td>"
            f"<td>{html.escape(r['jaggy_region_ranges_0based'])}</td></tr>")

    scratch = meta.get("scratch_feature")
    scratch_html = ""
    if scratch:
        hint = scratch["recon_row_hint"]
        track = scratch.get("recon_row_track_0based") or []
        track_txt = ""
        if track and track[6] is not None and track[21] is not None:
            track_txt = (f"真值轨迹行（重建帧 0-based）在注入段 frame6≈{track[6]} "
                         f"平滑迁移到 frame21≈{track[21]}；逐帧坐标见诊断 CSV 列 "
                         f"`scratch_track_recon_row_0based`。")
        scratch_html = (
            '<div class="scratch"><h4>横纹定位（坐标对应重建帧实际像素行，0-based 半开区间）</h4>'
            f'<p>标志性横纹/结垢脊位于高场景第 <code>{scratch["tall_scene_row"]}</code> 场行，'
            f'全段重建帧行区约 <code>[{hint[0]},{hint[1]})</code>。{html.escape(track_txt)}</p>'
            '<p>下方三联图依次为：'
            '按错误标记组装的基线（橙框=标记基线锯齿区）、按裁定场序重建、自适应去交错（红框=残留锯齿区）。'
            '若横纹在正确重建与去交错后仍为连续单条结构且位置跨帧稳定，则为真实结垢；'
            '仅在标记基线中呈隔行双线/锯齿并随场序翻转，则为交错伪影。</p></div>'
        )

    return f"""
    <section class="clip" id="{cid}">
      <h3>{html.escape(meta['title'])} <code>{cid}</code>
        <span class="role">{html.escape(meta['sample_role'])}</span></h3>
      <p>真值场序：<code>{html.escape(meta['truth_field_order'])}</code>；
         方式分布：{html.escape(method_txt)}；超阈值帧：{html.escape(over_txt)}</p>
      {scratch_html}
      <h4>逐帧接触图（红框为去交错后锯齿主要行区）</h4>
      <img class="contact" src="{contact_uri}" alt="contact {cid}"/>
      {('<h4>注入错误标记区间三联对照</h4><div class="triplets">' + ''.join(compare_imgs) + '</div>') if compare_imgs else ''}
      <details open><summary>逐帧合并诊断表（{len(rows)} 帧）</summary>
      <table class="diag"><thead><tr>
        <th>帧</th><th>裁定场序</th><th>置信度</th><th>R(odd_first)</th><th>R(even_first)</th>
        <th>声明标记</th><th>运动量(px)</th><th>阈值比较</th><th>去交错方式</th>
        <th>交错残留</th><th>锯齿比</th><th>锯齿行区[起,止)</th>
      </tr></thead><tbody>{''.join(table_rows)}</tbody></table></details>
    </section>"""


def _render_html(cfg: dict[str, Any], manifest: dict[str, Any],
                 all_rows: list[dict[str, str]], over_rows: list[dict[str, str]],
                 clip_blocks: list[str], round_rel: str,
                 cmp_banner: str = "") -> str:
    seed = cfg["generation_seed"]
    over_cards = "".join(
        f"<li><code>{html.escape(o['clip_id'])}#f{o['frame']:>03}</code> "
        f"{html.escape(o['deinterlace_method'])}，残留={o['comb_residual_deint']}，"
        f"锯齿区 {html.escape(o['jaggy_regions']) or '—'}</li>"
        for o in over_rows) or "<li>无超阈值帧</li>"
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<title>地热站隔行监测档案 · 合并诊断视图</title>
<style>
body{{font-family:-apple-system,"Segoe UI","Noto Sans CJK SC","Microsoft YaHei",sans-serif;
 margin:0;background:#f4f6f8;color:#1f2933;line-height:1.55}}
header{{background:#0f2a3d;color:#fff;padding:22px 32px}}
header h1{{margin:0 0 6px;font-size:22px}}
header p{{margin:2px 0;color:#c7d6e2;font-size:13px}}
main{{padding:20px 32px;max-width:1280px;margin:0 auto}}
section.clip{{background:#fff;border:1px solid #d9e2ec;border-radius:10px;padding:18px 22px;
 margin:18px 0;box-shadow:0 1px 3px rgba(15,42,61,.08)}}
h3{{margin-top:0;color:#0f2a3d}}
h4{{color:#243b53;border-bottom:1px solid #e4e7eb;padding-bottom:4px}}
code{{background:#eef2f6;padding:1px 6px;border-radius:4px;font-size:12px}}
.role{{font-size:12px;background:#d9ecff;color:#0b4a7a;padding:2px 8px;border-radius:10px;margin-left:8px}}
.contact{{width:100%;max-width:1100px;border:1px solid #cbd5e1;border-radius:6px;image-rendering:pixelated}}
.triplets{{display:flex;flex-wrap:wrap;gap:10px}}
.triplets figure{{margin:0;width:max-content}}
.triplets img{{width:420px;border:1px solid #cbd5e1;border-radius:4px;image-rendering:pixelated}}
.triplets figcaption{{font-size:11px;color:#52606d;text-align:center}}
table.diag{{border-collapse:collapse;width:100%;font-size:12px;margin-top:8px}}
table.diag th,table.diag td{{border:1px solid #d9e2ec;padding:4px 6px;text-align:right;white-space:nowrap}}
table.diag th{{background:#eef2f6;position:sticky;top:0}}
table.diag td:nth-child(2),table.diag td:nth-child(6),table.diag td:nth-child(9),
table.diag td:nth-child(12){{text-align:left}}
tr.flag{{background:#fff1f2}}
.opp{{color:#b91c1c;font-weight:700;font-size:11px}}
.scratch{{background:#fffbeb;border:1px solid #fcd34d;border-radius:8px;padding:10px 14px;margin:10px 0}}
.scratch h4{{border:none;margin:0 0 6px;color:#92400e}}
.over{{background:#fff;border:1px solid #fecaca;border-radius:10px;padding:14px 22px}}
.over ul{{margin:6px 0;padding-left:20px;font-size:13px}}
footer{{color:#7b8794;font-size:12px;padding:18px 32px}}
.cmpok{{background:#ecfdf5;border:1px solid #34d399;color:#065f46;border-radius:10px;
 padding:12px 18px;margin:0 0 16px;font-size:14px}}
.cmpbad{{background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;border-radius:10px;
 padding:12px 18px;margin:0 0 16px;font-size:14px}}
</style></head><body>
<header>
  <h1>地热站井下摄像隔行监测档案 · 合并诊断视图</h1>
  <p>固定种子 {seed} ｜ 轮次：{html.escape(round_rel)} ｜ 共 {len(all_rows)} 帧诊断记录</p>
  <p>行区坐标均为重建帧实际像素坐标（0-based，区间半开 [row_start,row_end)）；红框=去交错后锯齿区，橙框=错误标记基线锯齿区。</p>
</header>
<main>
  {cmp_banner}
  <div class="over"><h3 style="margin-top:0">超阈值帧清单（交错残留 / 锯齿）</h3><ul>{over_cards}</ul></div>
  {''.join(clip_blocks)}
</main>
<footer>本视图由 `run_pipeline.py diagnostic` 生成；明细数据见 `outputs/reports/diagnostic_view.csv`，
超阈值清单见 `outputs/reports/over_threshold_frames.csv`。</footer>
</body></html>"""


def cmd_diagnostic(args: Any) -> None:
    root = Path(args.root) if getattr(args, "root", None) else ROOT
    from .common import load_config

    cfg = load_config(root)
    round_rel = getattr(args, "round", None)
    summary = build_diagnostic_view(root, cfg, round_rel)
    manifest = load_json(root / cfg["data"]["manifest"])
    build_overview_from_frames(root, cfg, resolve(root, summary["round"]),
                               resolve(root, cfg["output"]["reports_dir"]), manifest)
    print(f"[diagnostic] 导出 {summary['total_frame_rows']} 行诊断视图 -> {summary['diagnostic_html']}")
