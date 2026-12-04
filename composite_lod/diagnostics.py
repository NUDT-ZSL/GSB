from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .persistence import now_utc_iso


HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>复合材料铺层 LOD 诊断视图</title>
<style>
  :root {
    --bg: #0b1020; --panel: #141b2e; --panel-2: #1b2440; --text: #e8edf8;
    --muted: #9fabc7; --line: #2a3554; --accent: #55d6ff; --good: #55e0a0;
    --warn: #ffd166; --bad: #ff6b57; --damage: #ff5a3c;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text); font: 14px/1.55 system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
  header { padding: 18px 24px; border-bottom: 1px solid var(--line); background: linear-gradient(135deg, #111a31, #0b1020); }
  h1 { margin: 0 0 4px; font-size: 20px; }
  .sub { color: var(--muted); font-size: 13px; }
  main { padding: 18px 24px 48px; max-width: 1500px; margin: 0 auto; }
  .controls { display: flex; flex-wrap: wrap; gap: 12px; align-items: end; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 14px; margin-bottom: 16px; }
  label { display: flex; flex-direction: column; gap: 5px; color: var(--muted); font-size: 12px; }
  select, button { background: var(--panel-2); color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; font: inherit; }
  button { cursor: pointer; }
  button:hover, select:hover { border-color: var(--accent); }
  button.active { background: #16465c; border-color: var(--accent); color: #e9fbff; }
  .button-row { display: flex; gap: 6px; }
  .grid { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(360px, 1fr); gap: 16px; align-items: start; }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 14px; margin-bottom: 16px; }
  .card h2 { margin: 0 0 12px; font-size: 16px; }
  .image-wrap { background: #05070d; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; display: grid; place-items: center; min-height: 320px; }
  img.frame { width: 100%; height: auto; display: block; }
  .checker { background-image: linear-gradient(45deg,#20283e 25%,transparent 25%),linear-gradient(-45deg,#20283e 25%,transparent 25%),linear-gradient(45deg,transparent 75%,#20283e 75%),linear-gradient(-45deg,transparent 75%,#20283e 75%); background-size: 18px 18px; background-position: 0 0,0 9px,9px -9px,-9px 0; }
  .meta { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 0; }
  .pill { border: 1px solid var(--line); background: var(--panel-2); border-radius: 999px; padding: 3px 10px; color: var(--muted); font-size: 12px; }
  .pill strong { color: var(--text); }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { border-bottom: 1px solid var(--line); padding: 7px 8px; text-align: left; vertical-align: top; }
  th { color: var(--muted); font-weight: 600; position: sticky; top: 0; background: var(--panel); }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .badge { display: inline-block; border-radius: 6px; padding: 1px 7px; font-weight: 700; font-size: 12px; }
  .lod0 { background: rgba(85,224,160,.16); color: var(--good); border: 1px solid rgba(85,224,160,.4); }
  .lod1 { background: rgba(85,214,255,.14); color: var(--accent); border: 1px solid rgba(85,214,255,.35); }
  .lod2 { background: rgba(255,209,102,.14); color: var(--warn); border: 1px solid rgba(255,209,102,.35); }
  .lod3, .lod4 { background: rgba(255,107,87,.14); color: var(--bad); border: 1px solid rgba(255,107,87,.35); }
  .damage { color: #fff; background: var(--damage); border: 1px solid #ff9a86; }
  .morph { color: #0b1020; background: var(--warn); border: 1px solid #ffe0a3; }
  .small { color: var(--muted); font-size: 12px; }
  .table-scroll { max-height: 520px; overflow: auto; border: 1px solid var(--line); border-radius: 10px; }
  .compare-grid { display: grid; grid-template-columns: repeat(auto-fit,minmax(150px,1fr)); gap: 8px; }
  .compare-cell { border: 1px solid var(--line); border-radius: 8px; padding: 8px; background: var(--panel-2); }
  .compare-cell.diff { border-color: var(--warn); box-shadow: 0 0 0 1px rgba(255,209,102,.25) inset; }
  .footer { color: var(--muted); font-size: 12px; margin-top: 18px; }
  @media (max-width: 1050px) { .grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<header>
  <h1>复合材料层合板 · 铺层 LOD 选择与损伤诊断视图</h1>
  <div class="sub">固定种子样本 / 逐帧相机 / 屏幕误差阈值 / 几何渐变混合 / 损伤区域强制 L0 与高亮轮廓</div>
</header>
<main>
  <section class="controls">
    <label>阈值轮次
      <select id="roundSelect"></select>
    </label>
    <label>相机帧
      <select id="frameSelect"></select>
    </label>
    <div class="button-row">
      <button id="prevFrame">← 上一帧</button>
      <button id="nextFrame">下一帧 →</button>
    </div>
    <label>图像视图
      <div class="button-row">
        <button data-view="composite" class="active">最终叠加图</button>
        <button data-view="render">基础渲染</button>
        <button data-view="highlight">高亮叠加</button>
      </div>
    </label>
    <div class="pill" id="campaignPill"></div>
  </section>

  <div class="grid">
    <section>
      <div class="card">
        <h2 id="imageTitle">渲染图像</h2>
        <div class="image-wrap" id="imageWrap"><img class="frame" id="frameImage" alt="LOD render"></div>
        <div class="meta" id="imageMeta"></div>
      </div>
      <div class="card">
        <h2>同帧跨轮次层级对比</h2>
        <div class="table-scroll">
          <table>
            <thead><tr><th>铺层</th><th>轮次 / 阈值</th><th class="num">原始选择</th><th class="num">有效层级</th><th class="num">屏幕误差 px</th><th>损伤强制</th></tr></thead>
            <tbody id="compareBody"></tbody>
          </table>
        </div>
      </div>
    </section>
    <section>
      <div class="card">
        <h2>当前帧每层诊断</h2>
        <div class="table-scroll">
          <table>
            <thead><tr><th>铺层</th><th class="num">原始→有效</th><th class="num">误差/阈值 px</th><th class="num">视深/缩放</th><th>状态</th></tr></thead>
            <tbody id="layerBody"></tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <h2>帧统计与切换事件</h2>
        <div id="frameStats" class="small"></div>
      </div>
    </section>
  </div>
  <div class="footer">所有记录由本地 NumPy 渲染内核生成；图片、JSON、CSV、Markdown 与轮次清单均保存在 `output/campaigns/`。</div>
</main>
<script id="diagnostic-data" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById('diagnostic-data').textContent);
const state = { roundId: DATA.rounds[0].round_id, frameIndex: DATA.frames[0].index, view: 'composite' };
const roundSelect = document.getElementById('roundSelect');
const frameSelect = document.getElementById('frameSelect');
const frameImage = document.getElementById('frameImage');
const imageWrap = document.getElementById('imageWrap');
const imageTitle = document.getElementById('imageTitle');
const imageMeta = document.getElementById('imageMeta');
const layerBody = document.getElementById('layerBody');
const compareBody = document.getElementById('compareBody');
const frameStats = document.getElementById('frameStats');
document.getElementById('campaignPill').textContent = 'Campaign ' + DATA.campaign_id;

DATA.rounds.forEach(round => {
  const option = document.createElement('option');
  option.value = round.round_id;
  option.textContent = round.label + ' (' + Number(round.threshold_px).toFixed(2) + ' px)';
  roundSelect.appendChild(option);
});
DATA.frames.forEach(frame => {
  const option = document.createElement('option');
  option.value = frame.index;
  option.textContent = String(frame.index).padStart(3, '0') + ' ' + frame.name;
  frameSelect.appendChild(option);
});

function currentRound() { return DATA.rounds.find(r => r.round_id === state.roundId); }
function currentFrameRecord(round) { return round.frames.find(f => f.frame_index === state.frameIndex); }
function levelBadge(level) { return '<span class="badge lod' + level + '">L' + level + '</span>'; }
function pad3(value) { return String(value).padStart(3, '0'); }
function imageUrl(round, view, frameIndex) {
  const prefix = DATA.web_prefix ? DATA.web_prefix + '/' : '';
  const dir = view === 'render' ? 'renders' : view === 'highlight' ? 'highlights' : 'composites';
  const ext = view === 'highlight' ? 'png' : 'png';
  return prefix + round.round_id + '/' + dir + '/frame_' + pad3(frameIndex) + '.' + ext;
}

function renderImage() {
  const round = currentRound();
  const frame = currentFrameRecord(round);
  frameImage.src = imageUrl(round, state.view, state.frameIndex);
  imageWrap.classList.toggle('checker', state.view === 'highlight');
  imageTitle.textContent = 'Frame ' + pad3(state.frameIndex) + ' · ' + frame.name + ' · ' + document.querySelector('button[data-view="' + state.view + '"]').textContent.trim();
  imageMeta.innerHTML =
    '<span class="pill">相机位置 <strong>[' + frame.camera.position.map(v => Number(v).toFixed(2)).join(', ') + ']</strong></span>' +
    '<span class="pill">目标 <strong>[' + frame.camera.target.map(v => Number(v).toFixed(2)).join(', ') + ']</strong></span>' +
    '<span class="pill">FOV <strong>' + frame.camera.fov_y_deg.toFixed(1) + '°</strong></span>' +
    '<span class="pill">阈值 <strong>' + Number(round.threshold_px).toFixed(2) + ' px</strong></span>';
}

function renderLayers() {
  const round = currentRound();
  const frame = currentFrameRecord(round);
  layerBody.innerHTML = '';
  frame.layers.forEach(layer => {
    const tr = document.createElement('tr');
    const damage = layer.damage_override.active;
    const sw = layer.switch || {};
    const morph = sw.morph || null;
    let status = '';
    if (damage) status += '<span class="badge damage">损伤强制 L0</span> ';
    if (sw.changed) status += '<span class="badge morph">混合 ' + Number(morph.weight).toFixed(2) + '</span> ';
    if (!damage && !sw.changed) status += '<span class="small">阈值选择</span>';
    tr.innerHTML =
      '<td><strong>' + layer.layer_name + '</strong><br><span class="small">depth ' + layer.view_depth_world.toFixed(2) + ' m</span></td>' +
      '<td class="num">' + levelBadge(layer.raw_selected_level) + ' → ' + levelBadge(layer.selected_level) + '</td>' +
      '<td class="num">' + layer.selected_screen_error_px.toFixed(3) + ' / ' + layer.threshold_px.toFixed(2) + '<br><span class="small">scale ' + layer.projection_scale_px_per_world.toFixed(1) + ' px/m</span></td>' +
      '<td class="num">' + layer.view_depth_world.toFixed(2) + '<br><span class="small">' + layer.level_screen_errors.length + ' 级</span></td>' +
      '<td>' + status + (damage ? '<br><span class="small">' + layer.damage_override.marker_ids.join(', ') + '</span>' : '') + '</td>';
    layerBody.appendChild(tr);
  });
  const stat = round.stats.frames.find(s => s.frame_index === state.frameIndex);
  frameStats.innerHTML =
    '<div>所选误差分布 px：min ' + stat.selected_screen_error_distribution_px.min.toFixed(3) +
    ' / p50 ' + stat.selected_screen_error_distribution_px.median.toFixed(3) +
    ' / max ' + stat.selected_screen_error_distribution_px.max.toFixed(3) + '</div>' +
    '<div>切换次数：<strong>' + stat.switch_count + '</strong>；损伤强制层数：<strong>' + stat.damage_forced_layer_count + '</strong>；被拒绝粗层级候选：' + stat.rejected_over_threshold_candidate_count + '</div>' +
    (stat.switch_events.length ? '<div style="margin-top:6px">' + stat.switch_events.map(e => e.layer_name + ' L' + e.previous_level + '→L' + e.current_level + ' @w=' + e.morph.weight).join('<br>') + '</div>' : '<div style="margin-top:6px">本帧无层级切换。</div>');
}

function renderComparison() {
  compareBody.innerHTML = '';
  DATA.comparison.rows.filter(row => row.frame_index === state.frameIndex).forEach(row => {
    DATA.rounds.forEach(round => {
      const item = row.rounds[round.round_id];
      const tr = document.createElement('tr');
      const differs = row.differs_across_rounds;
      tr.className = differs ? 'diff-row' : '';
      tr.innerHTML =
        '<td>' + row.layer_name + '</td>' +
        '<td>' + round.label + '<br><span class="small">' + Number(round.threshold_px).toFixed(2) + ' px</span></td>' +
        '<td class="num">' + levelBadge(item.raw_selected_level) + '</td>' +
        '<td class="num">' + levelBadge(item.selected_level) + (item.damage_active ? ' <span class="badge damage">D</span>' : '') + '</td>' +
        '<td class="num">' + Number(item.selected_screen_error_px).toFixed(3) + '</td>' +
        '<td>' + (item.damage_active ? '是' : '否') + '</td>';
      compareBody.appendChild(tr);
    });
  });
}

function renderAll() {
  roundSelect.value = state.roundId;
  frameSelect.value = String(state.frameIndex);
  renderImage(); renderLayers(); renderComparison();
}
roundSelect.addEventListener('change', () => { state.roundId = roundSelect.value; renderAll(); });
frameSelect.addEventListener('change', () => { state.frameIndex = Number(frameSelect.value); renderAll(); });
document.getElementById('prevFrame').addEventListener('click', () => {
  const index = DATA.frames.findIndex(f => f.index === state.frameIndex);
  state.frameIndex = DATA.frames[(index - 1 + DATA.frames.length) % DATA.frames.length].index; renderAll();
});
document.getElementById('nextFrame').addEventListener('click', () => {
  const index = DATA.frames.findIndex(f => f.index === state.frameIndex);
  state.frameIndex = DATA.frames[(index + 1) % DATA.frames.length].index; renderAll();
});
document.querySelectorAll('[data-view]').forEach(button => {
  button.addEventListener('click', () => {
    state.view = button.dataset.view;
    document.querySelectorAll('[data-view]').forEach(b => b.classList.toggle('active', b === button));
    renderImage();
  });
});
renderAll();
</script>
</body>
</html>
"""


def write_diagnostic_html(path: str | Path, data: dict[str, Any]) -> Path:
    payload = dict(data)
    payload["generated_at_utc"] = now_utc_iso()
    json_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    json_text = json_text.replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__DATA__", json_text)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(html, encoding="utf-8")
    temporary.replace(path)
    return path
