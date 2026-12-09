import{s as l,C}from"./index-BUdzphBf.js";function a(e){return String(e).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&apos;")}function v(e){const x=l(e),h=760,f=390,r=x.destinations.slice(0,6),$=Math.max(1,...r.map(t=>t.count)),d=72,u=34,i=190,n=360,m=r.map((t,o)=>{const s=d+o*u,c=Math.round(t.count/$*n);return`
        <text x="24" y="${s+18}" class="chart-label">${a(t.name)}（${a(t.code)}）</text>
        <rect x="${i}" y="${s+4}" width="${n}" height="22" rx="5" fill="#e8eef7"></rect>
        <rect x="${i}" y="${s+4}" width="${c}" height="22" rx="5" fill="#2563eb"></rect>
        <text x="${i+c+10}" y="${s+21}" class="chart-value">${t.count} 条</text>`}).join(""),p=286,y=e.dockStatus.slice(0,6).map((t,o)=>{const s=p+o*18,c=t.capacity>0?t.occupancy/t.capacity:0,g=Math.round(150*c),S=t.status==="maintenance"?"#b45309":t.status==="occupied"?"#dc2626":"#16a34a";return`
        <text x="24" y="${s+12}" class="chart-small">${a(t.zoneName)}</text>
        <rect x="170" y="${s+2}" width="150" height="11" rx="4" fill="#e8eef7"></rect>
        <rect x="170" y="${s+2}" width="${g}" height="11" rx="4" fill="${S}"></rect>
        <text x="330" y="${s+12}" class="chart-small">${t.occupancy}/${t.capacity}</text>`}).join("");return`
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${h} ${f}" role="img" aria-label="${a(e.code)} 条目与装卸区图表" data-chart-version="${C}">
      <style>
        .chart-title { font: 700 20px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #10233f; }
        .chart-section { font: 700 14px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #334155; }
        .chart-label { font: 500 13px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #1f2937; }
        .chart-value { font: 700 13px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #1d4ed8; }
        .chart-small { font: 500 11px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #334155; }
      </style>
      <text x="24" y="34" class="chart-title">${a(e.code)} · 目的地条目分布与月台占用</text>
      <text x="24" y="58" class="chart-section">包裹条目摘要：${e.items.length} 条引用 / ${l(e).uniquePackages} 个唯一包裹</text>
      ${m}
      <text x="24" y="270" class="chart-section">装卸区状态（图表资源在跨标签 Broker 中仅加载一次）</text>
      ${y}
    </svg>`}export{C as CHART_RENDERER_VERSION,v as renderDispatchChartSvg};
