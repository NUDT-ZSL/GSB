"""生成 output/dashboard.html：管理员按页回看各层与误差统计。"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from .config import DASHBOARD, SEARCH_MANIFEST
from .imaging import read_json
from .review import latest_verdict_for
from .store import current_version, iter_page_reports


CSS = """
body{font-family:-apple-system,"Segoe UI","Noto Sans CJK SC",sans-serif;margin:0;background:#f4f1ea;color:#222}
header.top{background:#7a1f1a;color:#fff;padding:18px 28px;position:sticky;top:0;z-index:9}
header.top h1{margin:0 0 6px;font-size:20px}
nav a{color:#ffd9c2;margin-right:14px;text-decoration:none;font-size:14px}
.card{background:#fff;margin:22px 28px;border:1px solid #ddd6c8;border-radius:10px;overflow:hidden;box-shadow:0 1px 4px rgba(0,0,0,.06)}
.card header{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:14px 20px;border-bottom:1px solid #eee}
.card header h2{margin:0;font-size:18px}
.scenario{color:#8a6d3b;font-size:13px;background:#fcf3e2;padding:2px 8px;border-radius:10px}
.ver{margin-left:auto;color:#888;font-size:12px}
.badge{padding:3px 10px;border-radius:12px;font-size:12px;font-weight:600}
.badge.ok{background:#e6f4ea;color:#1e7d32}
.badge.warn{background:#fff4e0;color:#b35900}
.badge.bad{background:#fde7e9;color:#b3261e}
.body{display:flex;gap:18px;padding:16px 20px;flex-wrap:wrap}
.imgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;flex:3;min-width:520px}
figure{margin:0;background:#faf8f3;border:1px solid #e6e0d2;border-radius:8px;padding:6px;text-align:center}
figure img{max-width:100%;height:auto;border-radius:4px}
figcaption{font-size:12px;color:#666;margin-top:4px}
.side{flex:2;min-width:300px;max-width:460px}
.triggers{padding-left:18px;font-size:13px;line-height:1.5}
.triggers code{background:#f3ede2;padding:1px 4px;border-radius:4px}
li.none{color:#1e7d32;list-style:none;margin-left:-18px}
table.metrics{border-collapse:collapse;width:100%;font-size:12px;margin:6px 0}
table.metrics td{border-bottom:1px solid #f0ece2;padding:3px 6px;vertical-align:top}
table.metrics td:first-child{color:#777;width:55%}
.links a{font-size:12px;color:#7a1f1a}
.verdict{background:#f7f3ea;border-left:3px solid #7a1f1a;padding:8px 10px;font-size:13px}
h3{font-size:14px;margin:14px 0 6px}
"""


def _img(src: str, caption: str) -> str:
    return (f'<figure><img loading="lazy" src="{html.escape(src)}" '
            f'alt="{html.escape(caption)}"><figcaption>{html.escape(caption)}</figcaption></figure>')


def _status_badge(report: dict[str, Any]) -> str:
    pid = report["page_id"]
    verdict = latest_verdict_for(pid)
    cur = current_version(pid)
    if verdict and int(verdict.get("mask_version_num", -1)) == cur:
        if verdict["decision"] == "reject":
            return '<span class="badge bad">裁决不采信 · 禁入检索库</span>'
        return '<span class="badge ok">裁决采信 · 可入检索库</span>'
    if report.get("review_required"):
        return '<span class="badge warn">需人工复核（待裁决）</span>'
    return '<span class="badge ok">无触发指标 · 候选可入库</span>'


def _card(r: dict[str, Any], search_status: dict[str, Any]) -> str:
    pid = r["page_id"]
    n = r.get("mask_version_num", current_version(pid))
    m = r["metrics"]
    triggers = r.get("review_triggers", [])
    if triggers:
        trig_html = "".join(
            f'<li><code>{html.escape(t["code"])}</code> {html.escape(t["message"])}</li>'
            for t in triggers
        )
    else:
        trig_html = '<li class="none">无复核触发指标</li>'
    verdict = latest_verdict_for(pid)
    if verdict:
        verdict_html = (
            f'<p class="verdict">裁决 <b>{html.escape(verdict["verdict_id"])}</b> '
            f'{html.escape(verdict["decision"])} by {html.escape(verdict["reviewer"])} '
            f'@ {html.escape(verdict["mask_version"])}<br>{html.escape(verdict["reason"])}</p>'
        )
    else:
        verdict_html = ""
    ss = search_status.get(pid, {})
    imgs = "".join([
        _img(f"../data/samples/{pid}/scan.png", "原始扫描图"),
        _img(f"pages/{pid}/masks/seal_mask_v{n}.png", f"印章层掩膜 {r['mask_version']}"),
        _img(f"pages/{pid}/masks/text_mask_v{n}.png", "文字层掩膜（重建后）"),
        _img(f"pages/{pid}/layers/text_reconstructed_v{n}.png", "重建巡检文字图像"),
        _img(f"pages/{pid}/layers/background_v{n}.png", "修补背景层"),
        _img(f"pages/{pid}/masks/cross_assignment_color_v{n}.png", "交叉区归属着色"),
        _img(f"pages/{pid}/masks/direction_field_v{n}.png", "笔画方向场"),
    ])
    metric_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{html.escape(str(v))}</td></tr>"
        for k, v in m.items()
        if not isinstance(v, (list, dict))
    )
    return f"""
<section class="card" id="{html.escape(pid)}">
  <header><h2>{html.escape(pid)}</h2>
  <span class="scenario">{html.escape(r.get('scenario', ''))}</span>
  {_status_badge(r)}
  <span class="ver">掩膜版本 {html.escape(r.get('mask_version', ''))}</span></header>
  <div class="body">
    <div class="imgs">{imgs}</div>
    <div class="side">
      <h3>复核触发</h3><ul class="triggers">{trig_html}</ul>
      {verdict_html}
      <h3>检索库状态</h3><p>{html.escape(ss.get('admission_status', '未构建'))} — {html.escape(ss.get('admission_basis', ''))}</p>
      <h3>分离指标</h3><table class="metrics">{metric_rows}</table>
      <p class="links">
        <a href="pages/{pid}/reports/error_report_v{n}.json">误差报告 JSON</a> ·
        <a href="pages/{pid}/decisions/crossing_decisions_v{n}.json">交叉判定依据</a> ·
        <a href="pages/{pid}/stats/lab_stats_v{n}.json">Lab 分布统计</a> ·
        <a href="pages/{pid}/stats/background_stats_v{n}.json">背景残差统计</a> ·
        <a href="pages/{pid}/mask_versions.json">掩膜版本台账</a>
      </p>
    </div>
  </div>
</section>"""


def build_dashboard() -> Path:
    reports = iter_page_reports()
    search = read_json(SEARCH_MANIFEST) if SEARCH_MANIFEST.exists() else {"pages": []}
    search_status = {e["page_id"]: e for e in search.get("pages", [])}
    nav = "".join(f'<a href="#{html.escape(r["page_id"])}">{html.escape(r["page_id"])}</a>'
                  for r in reports)
    cards = "".join(_card(r, search_status) for r in reports)
    doc = (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>步道维护档案 · 分层处理回看台</title><style>" + CSS + "</style></head><body>"
        "<header class=\"top\"><h1>步道维护档案 · 扫描件分层归档处理台（按页回看）</h1>"
        f"<nav>{nav}<a href=\"../review/review_ledger.md\">复核台账</a> · "
        "<a href=\"../reports/separation_error_list.csv\">误差清单 CSV</a> · "
        "<a href=\"../search/search_manifest.json\">检索库清单</a></nav></header>"
        f"<main>{cards}</main></body></html>"
    )
    DASHBOARD.parent.mkdir(parents=True, exist_ok=True)
    DASHBOARD.write_text(doc, encoding="utf-8")
    return DASHBOARD
