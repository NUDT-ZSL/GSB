from __future__ import annotations

import html
from pathlib import Path
from typing import Any


def esc(value: Any) -> str:
    if value is None:
        return "<span class='muted'>—</span>"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        if abs(value) >= 1000:
            return f"{value:.3g}"
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return html.escape(str(value))


def table(rows: list[dict[str, Any]], columns: list[tuple[str, str]] | None = None, *, class_name: str = "data") -> str:
    if not rows:
        return "<p class='muted'>无记录</p>"
    if columns is None:
        columns = [(key, key) for key in rows[0].keys()]
    head = "".join(f"<th>{html.escape(label)}</th>" for _, label in columns)
    body_rows = []
    for row in rows:
        cells = []
        for key, _ in columns:
            value = row.get(key)
            if key in {"status", "code"} and isinstance(value, str):
                cells.append(f"<td>{badge(value)}</td>")
            elif key.endswith("_hex") or key == "color_hex":
                color = str(value or "#888888")
                cells.append(
                    f"<td><span class='swatch' style='background:{html.escape(color)}'></span>"
                    f"<code>{html.escape(color)}</code></td>"
                )
            elif key == "pixel_set_file" and value:
                cells.append(f"<td><a href='{html.escape(str(value))}'>{html.escape(str(value))}</a></td>")
            elif isinstance(value, (dict, list)):
                cells.append(f"<td><code>{html.escape(str(value))}</code></td>")
            else:
                cells.append(f"<td>{esc(value)}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table class='{class_name}'><thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"


def badge(status: str) -> str:
    text = html.escape(str(status))
    normalized = str(status).upper()
    if any(token in normalized for token in ("OK", "CONSISTENT", "PASS", "MATCH", "TRUE")):
        cls = "badge ok"
    elif any(token in normalized for token in ("REVERSED", "E_MASK", "E_MONOTONE", "E_LOW", "FAIL", "ANOMALOUS", "E_OFFSET")):
        cls = "badge bad"
    elif "UNJUDGEABLE" in normalized or "WARN" in normalized:
        cls = "badge warn"
    else:
        cls = "badge neutral"
    return f"<span class='{cls}'>{text}</span>"


def image_card(src: str, title: str, caption: str = "") -> str:
    return (
        f"<figure class='card'><a href='{html.escape(src)}' target='_blank'>"
        f"<img loading='lazy' src='{html.escape(src)}' alt='{html.escape(title)}'></a>"
        f"<figcaption><strong>{html.escape(title)}</strong>{('<br>' + html.escape(caption)) if caption else ''}</figcaption></figure>"
    )


def share_bar(value: float) -> str:
    percent = max(0.0, min(1.0, float(value))) * 100.0
    return (
        "<div class='bar'><span style='width:"
        f"{percent:.2f}%'></span></div><code>{percent:.2f}%</code>"
    )


def render_report(context: dict[str, Any]) -> str:
    texture = context["texture"]
    monotone = context["monotone"]
    continuity_rows = context["continuity_rows"]
    offset_rows = context["offset_rows"]
    order = context["order"]
    ledger = context["ledger"]
    incremental = context["incremental"]
    replay = context["replay"]
    acceptance = context.get("acceptance")
    sample = context["sample"]

    texture_cards = f"""
    <div class='metrics'>
      <div class='metric'><span>主周期估计</span><strong>{esc(texture.get('period_px'))} px</strong></div>
      <div class='metric'><span>主方向估计</span><strong>{esc(texture.get('direction_deg'))}°</strong></div>
      <div class='metric'><span>峰背比</span><strong>{esc(texture.get('peak_to_background'))}</strong></div>
      <div class='metric'><span>周期不确定度</span><strong>{esc(texture.get('period_error_estimate_px'))} px</strong></div>
      <div class='metric'><span>纹理状态</span><strong>{badge(texture.get('status', 'OK'))}</strong></div>
    </div>
    """
    if texture.get("status") != "OK":
        texture_cards += f"<div class='alert bad'>{html.escape(str(texture.get('reason', '')))}</div>"

    image_grid = "".join(
        [
            image_card("outputs/scan.png", "笔画扫描图", "固定种子合成的含纤维与洇散扫描图"),
            image_card("layers/paper_base.png", "底色纸张层", "整数灰度真值层（复制到结果目录）"),
            image_card("layers/fiber_texture.png", "纸张纤维纹理层", "周期方向与周期真值已写入 ground_truth.json"),
            image_card("layers/ink_layer.png", "墨迹层", "顺序叠合后的整数墨迹层"),
            image_card("outputs/fiber_suppressed.png", "纸纹抑制图", "方向自适应陷波后的图像"),
            image_card("outputs/suppression_magnitude.png", "逐像素抑制量", "|扫描图 − 抑制图|，单位为灰度级"),
            image_card("outputs/separated_ink.png", "分离墨迹层", "软分割混合比例映射的墨迹浓度层"),
            image_card("outputs/separated_paper.png", "分离纸张层", "去除墨迹混合后的纸张估计"),
            image_card("outputs/mixing_ratio.png", "逐像素混合比例", "亮度越高表示墨迹混合权重越高"),
            image_card("outputs/mask_overlay.png", "掩码总览", "逐笔画掩码、名义边界与洇散外边界"),
            image_card("outputs/order_overlay.png", "笔顺覆盖叠合", "红色边界表示与标注顺序相反的笔画"),
        ]
    )

    review_cards = []
    for row in continuity_rows:
        stroke_id = row["stroke_id"]
        review_cards.append(
            f"""
            <section class='stroke-review'>
              <h3>笔画 {stroke_id} · 笔顺 {row.get('order')} · 连续性 {esc(row.get('continuity_score'))}</h3>
              <div class='review-grid'>
                <a href='outputs/stroke_review/stroke_{stroke_id:02d}_review.png' target='_blank'>
                  <img src='outputs/stroke_review/stroke_{stroke_id:02d}_review.png' alt='stroke {stroke_id} review'>
                </a>
                <div>
                  {table([row], [
                      ("continuity_score", "连续性评分"),
                      ("coverage_ratio", "高墨覆盖比例"),
                      ("core_mean_mix", "芯部平均混合比"),
                      ("core_mix_std", "芯部混合标准差"),
                      ("edge_continuity_component", "边界响应连续率"),
                  ])}
                  <p class='muted'>黄线为名义笔画边界；白线红点为边界样本，红线为法向梯度投影测得的洇散偏移。</p>
                </div>
              </div>
            </section>
            """
        )
    review_html = "".join(review_cards)

    offset_columns = [
        ("stroke_id", "笔画"),
        ("estimated_offset_px", "估计偏移 px"),
        ("truth_offset_px", "真值偏移 px"),
        ("abs_error_px", "绝对误差 px"),
        ("tolerance_px", "阈值 px"),
        ("valid_sample_count", "有效样本"),
        ("q10_offset_px", "P10"),
        ("q90_offset_px", "P90"),
        ("status", "核验状态"),
    ]
    continuity_columns = [
        ("stroke_id", "笔画"),
        ("order", "笔顺"),
        ("continuity_score", "连续性"),
        ("coverage_ratio", "覆盖比例"),
        ("core_mean_mix", "平均墨色"),
        ("core_mix_std", "墨色波动"),
        ("mean_core_gradient", "芯部梯度"),
        ("edge_continuity_component", "边缘连续"),
    ]
    order_columns = [
        ("stroke_a", "前笔画A"),
        ("stroke_b", "后笔画B"),
        ("order_a", "A序"),
        ("order_b", "B序"),
        ("overlap_pixels", "重叠像素"),
        ("earlier_stroke_id", "标注先写"),
        ("later_stroke_id", "标注后写"),
        ("overlap_median_gray", "交界带灰度"),
        ("reference_gray_earlier", "先写参考"),
        ("reference_gray_later", "后写参考"),
        ("observed_top_stroke_id", "观测覆盖者"),
        ("color_margin_gray", "证据间距"),
        ("status", "清单状态"),
        ("reason", "判定依据"),
    ]
    ledger_columns = [
        ("stroke_id", "笔画"),
        ("affected_pixel_count", "受影响像素"),
        ("ink_contribution_mass", "墨迹贡献量"),
        ("texture_suppression_amount_gray_levels", "纹理抑制量"),
        ("global_contribution_share", "全局贡献占比"),
        ("average_contribution_share_over_image", "整图平均占比"),
        ("mean_normalized_weight_in_influence_domain", "影响域归一权重"),
        ("pixel_set_file", "像素集合"),
    ]

    ledger_rows_html = table(ledger["rows"], ledger_columns)
    share_bars = "".join(
        f"<li><code>笔画 {stroke_id}</code>{share_bar(float(share))}</li>"
        for stroke_id, share in ledger.get("average_contribution_share_by_stroke", {}).items()
    )

    inc_arrays = incremental.get("comparison", {}).get("arrays", {})
    inc_rows = [
        {"array": name, **{key: value for key, value in details.items() if key in {
            "pixels_compared", "max_abs_diff", "tolerance_levels", "different_pixels",
            "exceed_tolerance_pixels", "consistent"}}}
        for name, details in inc_arrays.items()
    ]

    acceptance_html = ""
    if acceptance:
        checks = acceptance.get("checks", [])
        acceptance_html = f"""
        <section id='acceptance'>
          <h2>验收核对</h2>
          <div class='metrics'>
            <div class='metric'><span>验收结论</span><strong>{badge(acceptance.get('status', 'UNKNOWN'))}</strong></div>
            <div class='metric'><span>纹理周期误差</span><strong>{esc(acceptance.get('texture_period_error_px'))} px</strong></div>
            <div class='metric'><span>纹理方向误差</span><strong>{esc(acceptance.get('texture_direction_error_deg'))}°</strong></div>
            <div class='metric'><span>最大法向偏移误差</span><strong>{esc(acceptance.get('max_offset_error_px'))} px</strong></div>
          </div>
          {table(checks, [('name','验收项'),('expected','期望'),('actual','实测'),('status','结果'),('detail','说明')])}
        </section>
        """

    first_violation = monotone.get("first_violation")
    violation_html = (
        f"<pre class='json'>{html.escape(json_dumps(first_violation))}</pre>"
        if first_violation else "<p class='muted'>未发现超出容差的首个违反位置。</p>"
    )

    return f"""<!doctype html>
<html lang='zh-CN'>
<head>
<meta charset='utf-8'>
<meta name='viewport' content='width=device-width, initial-scale=1'>
<title>碑帖临本分层复核报告 - {html.escape(str(sample.get('sample_id', '')))}</title>
<style>
:root {{ --ink:#1f2933; --paper:#f7f3e9; --card:#fffdf7; --line:#d8cfbc; --accent:#8a5a2b; --bad:#b42318; --ok:#177245; --warn:#b54708; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font-family:'Noto Sans CJK SC','Microsoft YaHei',system-ui,sans-serif; color:var(--ink); background:var(--paper); line-height:1.55; }}
header {{ padding:32px 40px; background:linear-gradient(135deg,#2b2118,#5b432c); color:#fff8e8; }}
header h1 {{ margin:0 0 8px; font-size:28px; }}
header p {{ margin:2px 0; opacity:.86; }}
main {{ max-width:1280px; margin:0 auto; padding:24px 28px 64px; }}
section {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:22px 24px; margin:22px 0; box-shadow:0 2px 10px rgba(70,50,20,.06); }}
h2 {{ margin-top:0; border-left:5px solid var(--accent); padding-left:12px; }}
h3 {{ margin:18px 0 10px; }}
.metrics {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin:14px 0; }}
.metric {{ background:#f3eddf; border:1px solid var(--line); border-radius:10px; padding:12px 14px; display:flex; flex-direction:column; gap:4px; }}
.metric span {{ font-size:12px; color:#6b5d49; }}
.metric strong {{ font-size:18px; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(250px,1fr)); gap:14px; }}
.card {{ margin:0; background:#fff; border:1px solid var(--line); border-radius:10px; overflow:hidden; }}
.card img {{ width:100%; height:220px; object-fit:contain; background:#eee8da; display:block; }}
.card figcaption {{ padding:10px 12px; font-size:13px; }}
.table-wrap {{ overflow-x:auto; }}
table.data {{ border-collapse:collapse; width:100%; font-size:13px; margin:10px 0; }}
table.data th,table.data td {{ border:1px solid var(--line); padding:7px 9px; text-align:left; vertical-align:top; }}
table.data th {{ background:#efe6d3; font-weight:700; }}
table.data tbody tr:nth-child(even) {{ background:#faf6ec; }}
.badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:700; white-space:nowrap; }}
.badge.ok {{ background:#dcfae6; color:var(--ok); }}
.badge.bad {{ background:#fee4e2; color:var(--bad); }}
.badge.warn {{ background:#fef0c7; color:var(--warn); }}
.badge.neutral {{ background:#e4e7ec; color:#344054; }}
.alert {{ border-radius:10px; padding:12px 14px; margin:10px 0; }}
.alert.bad {{ background:#fee4e2; border:1px solid #fecdca; color:var(--bad); }}
.muted {{ color:#7a6f5d; font-size:12px; }}
.swatch {{ display:inline-block; width:14px; height:14px; border-radius:3px; border:1px solid #999; margin-right:6px; vertical-align:-2px; }}
.review-grid {{ display:grid; grid-template-columns:minmax(260px,420px) 1fr; gap:18px; align-items:start; }}
.stroke-review img {{ width:100%; border:1px solid var(--line); border-radius:8px; background:#eee; }}
.bar {{ display:inline-block; width:160px; height:10px; background:#e6ddca; border-radius:999px; overflow:hidden; vertical-align:middle; margin-right:8px; }}
.bar span {{ display:block; height:100%; background:linear-gradient(90deg,#8a5a2b,#d2a65a); }}
ul.shares {{ list-style:none; padding:0; display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:8px; }}
ul.shares li {{ display:flex; align-items:center; gap:8px; background:#f7f1e4; border:1px solid var(--line); border-radius:8px; padding:8px 10px; }}
pre.json {{ background:#2b2118; color:#f5e9d0; padding:12px; border-radius:8px; overflow:auto; font-size:12px; }}
a {{ color:#7a4a1f; }}
footer {{ color:#7a6f5d; font-size:12px; text-align:center; padding:20px; }}
@media (max-width:800px) {{ .review-grid {{ grid-template-columns:1fr; }} header {{ padding:24px 20px; }} main {{ padding:16px; }} }}
</style>
</head>
<body>
<header>
  <h1>碑帖临本扫描件 · 分层分离与逐笔画复核报告</h1>
  <p>样本：{html.escape(str(sample.get('sample_id', '')))}　固定种子：{esc(sample.get('seed'))}　尺寸：{esc(sample.get('width'))}×{esc(sample.get('height'))}</p>
  <p>程序：NumPy + 标准库确定性流水线；所有表格、像素集合与账本均可在 <code>results/latest</code> 中复核。</p>
</header>
<main>
  <section>
    <h2>总览结论</h2>
    <div class='metrics'>
      <div class='metric'><span>纹理估计</span><strong>{badge(texture.get('status', 'OK'))}</strong></div>
      <div class='metric'><span>洇散单调性</span><strong>{badge(monotone.get('status', 'OK'))}</strong></div>
      <div class='metric'><span>笔顺清单</span><strong>{badge(order.get('status', 'OK'))}</strong></div>
      <div class='metric'><span>逆序笔画</span><strong>{esc(', '.join(map(str, order.get('reversed_stroke_ids', []))) or '无')}</strong></div>
      <div class='metric'><span>增量一致性</span><strong>{badge('PASS' if incremental.get('consistent') else 'FAIL')}</strong></div>
      <div class='metric'><span>账本重放哈希</span><strong><code>{html.escape(str(replay.get('ledger_canonical_sha256', ''))[:16])}…</code></strong></div>
    </div>
    {acceptance_html}
  </section>

  <section>
    <h2>原始层与分离预览</h2>
    <div class='grid'>{image_grid}</div>
    <p class='muted'>逐像素数组：<a href='outputs/separation_maps.npz'>outputs/separation_maps.npz</a>（混合比例、抑制后浮点图、移除响应）；<a href='outputs/suppression_maps.npz'>outputs/suppression_maps.npz</a>（有符号抑制量、绝对抑制量、陷波增益）。</p>
  </section>

  <section>
    <h2>纤维周期与方向估计</h2>
    {texture_cards}
    <div class='table-wrap'>
      {table(texture.get('spectrum', {}).get('top_bins', []), [
          ('period_px','周期箱中心 px'), ('direction_deg','方向箱中心°'), ('energy','箱能量'), ('peak_to_background','峰/背景')])}
    </div>
    <p class='muted'>完整径向谱：<a href='tables/texture_radial_profile.csv'>tables/texture_radial_profile.csv</a>；角向谱：<a href='tables/texture_angular_profile.csv'>tables/texture_angular_profile.csv</a>；主峰箱：<a href='tables/texture_top_bins.csv'>tables/texture_top_bins.csv</a>。</p>
    <p><strong>陷波自适应：</strong>{html.escape(str(notch_bandwidth_text(context)))}</p>
  </section>

  <section>
    <h2>洇散边界单调性核验</h2>
    <div class='metrics'>
      <div class='metric'><span>检查边界样本</span><strong>{esc(monotone.get('checked_boundary_samples'))}</strong></div>
      <div class='metric'><span>单调过渡比例</span><strong>{esc(monotone.get('monotone_fraction'))}</strong></div>
      <div class='metric'><span>边界内平均混合比</span><strong>{esc(monotone.get('inner_mean_mix'))}</strong></div>
      <div class='metric'><span>边界外平均混合比</span><strong>{esc(monotone.get('outer_mean_mix'))}</strong></div>
    </div>
    <p>{html.escape(str(monotone.get('message', '')))}</p>
    <h3>首个违反位置</h3>
    {violation_html}
  </section>

  <section>
    <h2>逐笔画墨色连续性与法向偏移</h2>
    <h3>连续性评分</h3>
    <div class='table-wrap'>{table(continuity_rows, continuity_columns)}</div>
    <h3>法向梯度投影偏移表</h3>
    <div class='table-wrap'>{table(offset_rows, offset_columns)}</div>
    <p class='muted'>逐边界样本坐标与投影值见 <a href='tables/boundary_offset_samples.csv'>tables/boundary_offset_samples.csv</a>。</p>
    <h3>逐笔画复核图</h3>
    {review_html}
  </section>

  <section>
    <h2>笔顺覆盖关系清单</h2>
    <div class='table-wrap'>{table(order.get('checklist', []), order_columns)}</div>
    <p class='muted'>无重叠或证据不足的笔画对均标记为 UNJUDGEABLE；逆序笔画 ID：{esc(order.get('reversed_stroke_ids'))}，逆序对：{esc(order.get('reversed_pairs'))}。</p>
  </section>

  <section>
    <h2>逐笔画贡献账本</h2>
    <p>占比由各笔画影响域内的软化权重在每个像素归一化得到；<code>average_contribution_share_over_image</code> 是整幅 512×512 图像上的平均像素贡献占比。</p>
    <ul class='shares'>{share_bars}</ul>
    <div class='table-wrap'>{ledger_rows_html}</div>
    <p class='muted'>账本 JSON：<a href='ledger/ledger.json'>ledger/ledger.json</a>；权重图：<a href='ledger/ledger_maps.npz'>ledger/ledger_maps.npz</a>；每笔画受影响像素 CSV 见上表链接，也可用 <code>python main.py ledger --stroke-id 3</code> 反查。</p>
  </section>

  <section>
    <h2>单笔画掩码修正与增量一致性</h2>
    <p>修正：笔画 {esc(incremental.get('correction', {}).get('stroke_id'))}，操作 {esc(incremental.get('correction', {}).get('operation'))}，变更像素 {esc(incremental.get('correction', {}).get('changed_pixels'))}；影响域像素 {esc(incremental.get('affected_region_pixels'))}；容差 {esc(incremental.get('tolerance_levels'))} 个量化级。</p>
    <div class='table-wrap'>{table(inc_rows, [('array','比对数组'),('pixels_compared','像素数'),('max_abs_diff','最大差'),('tolerance_levels','容差'),('different_pixels','差异像素'),('exceed_tolerance_pixels','超容差'),('consistent','结论')])}</div>
    <pre class='json'>{html.escape(json_dumps(incremental.get('outside_unchanged', {})))}</pre>
    <p class='muted'>详细依据：<a href='incremental/incremental_consistency.json'>incremental/incremental_consistency.json</a>。</p>
  </section>

  <section>
    <h2>重放一致性</h2>
    <pre class='json'>{html.escape(json_dumps(replay))}</pre>
  </section>
</main>
<footer>calligraphy-pipeline · deterministic offline run · NumPy {np_version()}</footer>
</body>
</html>"""


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def np_version() -> str:
    try:
        import numpy as np
        return str(np.__version__)
    except Exception:
        return "unknown"


def notch_bandwidth_text(context: dict[str, Any]) -> str:
    notch = context.get("notch", {})
    return str(notch.get("bandwidth_adaptation", "未执行陷波"))


def write_report(path: str | Path, context: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(context), encoding="utf-8")
    return target
