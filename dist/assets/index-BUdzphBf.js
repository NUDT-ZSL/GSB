var W=Object.defineProperty;var X=(e,t,a)=>t in e?W(e,t,{enumerable:!0,configurable:!0,writable:!0,value:a}):e[t]=a;var b=(e,t,a)=>X(e,typeof t!="symbol"?t+"":t,a);(function(){const t=document.createElement("link").relList;if(t&&t.supports&&t.supports("modulepreload"))return;for(const r of document.querySelectorAll('link[rel="modulepreload"]'))s(r);new MutationObserver(r=>{for(const o of r)if(o.type==="childList")for(const n of o.addedNodes)n.tagName==="LINK"&&n.rel==="modulepreload"&&s(n)}).observe(document,{childList:!0,subtree:!0});function a(r){const o={};return r.integrity&&(o.integrity=r.integrity),r.referrerPolicy&&(o.referrerPolicy=r.referrerPolicy),r.crossOrigin==="use-credentials"?o.credentials="include":r.crossOrigin==="anonymous"?o.credentials="omit":o.credentials="same-origin",o}function s(r){if(r.ep)return;r.ep=!0;const o=a(r);fetch(r.href,o)}})();const Q="modulepreload",Y=function(e){return"/"+e},x={},Z=function(t,a,s){let r=Promise.resolve();if(a&&a.length>0){document.getElementsByTagName("link");const n=document.querySelector("meta[property=csp-nonce]"),d=n?.nonce||n?.getAttribute("nonce");r=Promise.allSettled(a.map(l=>{if(l=Y(l),l in x)return;x[l]=!0;const k=l.endsWith(".css"),w=k?'[rel="stylesheet"]':"";if(document.querySelector(`link[href="${l}"]${w}`))return;const c=document.createElement("link");if(c.rel=k?"stylesheet":Q,k||(c.as="script"),c.crossOrigin="",c.href=l,d&&c.setAttribute("nonce",d),document.head.appendChild(c),k)return new Promise((v,$)=>{c.addEventListener("load",v),c.addEventListener("error",()=>$(new Error(`Unable to preload CSS for ${l}`)))})}))}function o(n){const d=new Event("vite:preloadError",{cancelable:!0});if(d.payload=n,window.dispatchEvent(d),!d.defaultPrevented)throw n}return r.then(n=>{for(const d of n||[])d.status==="rejected"&&o(d.reason);return t().catch(o)})},m="SC-35f58e63ab3c",z="35f58e63ab3ca2d9a785d68c4e6a6af3324275d3429fa13f5b6124ec9eb844d9";function tt(e,t){const a={tabId:e,role:t,events:[],samples:[],firstReadableMs:null,firstReadableAtIso:null,markFirstReadable(s){a.firstReadableMs!==null||!s.ready||(a.firstReadableMs=performance.now(),a.firstReadableAtIso=new Date().toISOString(),a.event("first-readable",{readablePerfMs:a.firstReadableMs,itemCount:s.itemCount,dockCount:s.dockCount,missing:s.missing}))},recordSample(s){const r={...s,durationMs:s.visiblePerfMs-s.edgePerfMs};a.samples.push(r),a.event("interaction-sample",r)},event(s,r={}){a.events.push({atPerfMs:performance.now(),type:s,...r})}};return window.__WORKBENCH_AUDIT__=a,a}function E(){return new Promise(e=>{requestAnimationFrame(()=>{requestAnimationFrame(()=>e())})})}function K(){const e=window.location.hash.replace(/^#\/?/,"");return e==="track"?"track":e==="dock"?"dock":"dashboard"}function et(){return new URL(window.location.href).searchParams.get("tabId")||`tab-${crypto.randomUUID()}`}const at="sorting-center-multitab-workbench-v3",st="sorting-center-core-short-lock-v3",rt="sorting-center-chart-leader-lock-v3",S=`sorting-center:core:${m}`,B="dispatch-chart-svg-v3";function nt(e){try{const t=window.localStorage.getItem(e);return t?JSON.parse(t):null}catch{return null}}function D(e,t){try{return window.localStorage.setItem(e,JSON.stringify(t)),!0}catch{return!1}}const O=e=>new Promise(t=>setTimeout(t,e));class it{constructor(t,a=()=>{}){b(this,"tabId");b(this,"channel");b(this,"role","candidate");b(this,"chartRole","candidate");b(this,"leaderTabId",null);b(this,"chartLeaderTabId",null);b(this,"core",null);b(this,"corePromise");b(this,"resolveCore");b(this,"rejectCore");b(this,"pendingCharts",new Map);b(this,"chartHandler",null);b(this,"emitEvent");this.tabId=t,this.emitEvent=a,this.corePromise=new Promise((r,o)=>{this.resolveCore=r,this.rejectCore=o}),this.channel=new BroadcastChannel(at),this.channel.onmessage=r=>this.handleMessage(r.data);const s=nt(S);s&&s.buildId===m&&s.core?.batches?.length>0?(this.acceptCore(s.core,"local-storage-cache",{cache:!0}),this.role="cache",this.leaderTabId="local-storage-cache",this.emitEvent("shared-core-cache-hit",{tabId:t,cacheKey:S,batchCount:s.core.batches.length})):this.coordinateCore(),this.electChartLeader()}setChartHandler(t){this.chartHandler=t}whenCore(){return this.corePromise}post(t){this.channel.postMessage(t)}acceptCore(t,a,s){this.core=t,this.leaderTabId=a,this.resolveCore(t),this.emitEvent("shared-core-ready",{sourceTabId:a,...s,batchCount:t.batches.length})}async coordinateCore(){try{if(typeof navigator>"u"||!("locks"in navigator)){this.role="leader",this.leaderTabId=this.tabId,await this.fetchAndPublishCore("no-web-locks");return}let t=!1;if(await navigator.locks.request(st,{ifAvailable:!0},async r=>{r&&(t=!0,this.role="leader",this.leaderTabId=this.tabId,this.emitEvent("broker-role",{role:"leader",leaderTabId:this.tabId,lock:"core-short"}),await this.fetchAndPublishCore("web-lock-leader"))}),t)return;this.role="follower",this.emitEvent("broker-role",{role:"follower",localTabId:this.tabId});const a=O(4e3).then(()=>null);if(await Promise.race([this.corePromise,a]))return;this.emitEvent("core-follower-timeout-fallback",{tabId:this.tabId}),this.role="leader",this.leaderTabId=this.tabId,await this.fetchAndPublishCore("follower-timeout")}catch(t){this.emitEvent("broker-core-error",{error:t instanceof Error?t.message:String(t)}),this.rejectCore(t instanceof Error?t:new Error(String(t)))}}async fetchAndPublishCore(t){const a=performance.now(),s=`/data/batches.core.json?build=${encodeURIComponent(m)}&sourceTab=${encodeURIComponent(this.tabId)}`,r=await fetch(s,{headers:{"X-Tab-Id":this.tabId},cache:"default"});if(!r.ok)throw new Error(`共享批次数据加载失败: HTTP ${r.status}`);const o=await r.json(),n={buildId:m,core:o,cachedAt:new Date().toISOString()};D(S,n),this.acceptCore(o,this.tabId,{fetchPerfMs:performance.now()-a,network:t}),this.post({kind:"core-data",sourceTabId:this.tabId,core:o,buildId:m})}async electChartLeader(){try{if(typeof navigator>"u"||!("locks"in navigator)){this.chartRole="leader",this.chartLeaderTabId=this.tabId,this.post({kind:"chart-leader-announce",leaderTabId:this.tabId,buildId:m});return}await navigator.locks.request(rt,async()=>{this.chartRole="leader",this.chartLeaderTabId=this.tabId,this.emitEvent("chart-broker-role",{role:"chart-leader",leaderTabId:this.tabId}),this.post({kind:"chart-leader-announce",leaderTabId:this.tabId,buildId:m}),await new Promise(t=>{window.addEventListener("pagehide",()=>t(),{once:!0})})})}catch(t){this.emitEvent("chart-broker-lock-error",{error:t instanceof Error?t.message:String(t)})}}handleMessage(t){if(!(!t||t.buildId!==m)){if(t.kind==="core-data"){if(t.sourceTabId===this.tabId)return;this.role="follower",D(S,{buildId:m,core:t.core,cachedAt:new Date().toISOString()}),this.acceptCore(t.core,t.sourceTabId,{network:"broadcast-channel"});return}if(t.kind==="chart-leader-announce"){t.leaderTabId!==this.tabId&&this.chartRole==="candidate"&&(this.chartRole="follower"),this.chartLeaderTabId=t.leaderTabId,this.emitEvent("chart-leader-announced",{chartLeaderTabId:t.leaderTabId,localTabId:this.tabId});return}if(t.kind==="chart-request"){this.chartRole==="leader"&&this.chartHandler&&this.handleChartRequest(t);return}if(t.kind==="chart-result"){const a=this.pendingCharts.get(t.requestId);if(!a)return;clearTimeout(a.timer),this.pendingCharts.delete(t.requestId),t.ok&&t.svg?a.resolve(t.svg):a.reject(new Error(t.error??"图表共享渲染失败"))}}}async handleChartRequest(t){try{const a=await this.chartHandler({requestId:t.requestId,tabId:t.tabId,batchId:t.batchId});this.post({kind:"chart-result",requestId:t.requestId,ok:!0,svg:a,rendererVersion:B,buildId:m})}catch(a){this.post({kind:"chart-result",requestId:t.requestId,ok:!1,error:a instanceof Error?a.message:String(a),rendererVersion:B,buildId:m})}}async waitForChartLeader(){const t=Date.now()+1500;for(;!this.chartLeaderTabId&&Date.now()<t;)await O(20)}async requestChartSvg(t){if(await this.waitForChartLeader(),this.chartRole==="leader"&&this.chartHandler)return this.chartHandler({requestId:"local-chart",tabId:this.tabId,batchId:t});const a=crypto.randomUUID();return new Promise((s,r)=>{const o=setTimeout(()=>{this.pendingCharts.delete(a),r(new Error("图表跨标签共享请求超时"))},6e3);this.pendingCharts.set(a,{resolve:s,reject:r,timer:o}),this.post({kind:"chart-request",requestId:a,tabId:this.tabId,batchId:t,buildId:m})})}close(){this.channel.close();for(const t of this.pendingCharts.values())clearTimeout(t.timer);this.pendingCharts.clear()}}function ot(e,t){return t.epochMs!==e.epochMs?t.epochMs-e.epochMs:t.seq-e.seq}function ct(e){return[...e].sort(ot)}function A(e,t){return e.find(a=>a.batchId===t)}function dt(e){return new Set(e.items.map(t=>t.packageId)).size}function lt(e){const t=new Map;for(const a of e.items){const s=t.get(a.destinationCode)??{name:a.destinationName,count:0};s.count+=1,t.set(a.destinationCode,s)}return{itemReferences:e.items.length,uniquePackages:dt(e),destinations:[...t.entries()].map(([a,s])=>({code:a,...s})).sort((a,s)=>s.count-a.count||a.code.localeCompare(s.code))}}function M(e=document){const t=[],a=e.querySelector('[data-testid="critical-overview"]');(!a||a.dataset.ready!=="true")&&t.push("critical-overview-ready"),e.querySelector('[data-testid="batch-id"]')?.textContent?.trim()||t.push("batch-id");const r=e.querySelector('[data-testid="batch-attribution"]')?.textContent?.trim();(!r||r.length<12)&&t.push("batch-attribution");const o=e.querySelector('[data-testid="item-summary"]'),n=o?.querySelector('[data-testid="item-count"]')?.textContent?.trim()??"",d=Number(n.match(/\d+/)?.[0]??-1);(!o||d<0)&&t.push("item-summary");const l=e.querySelector('[data-testid="empty-batch-state"]'),k=e.querySelectorAll('[data-testid="batch-item-row"]').length;d===0&&!l&&t.push("empty-batch-state"),d>0&&k===0&&t.push("batch-item-rows");const w=e.querySelectorAll('[data-testid="dock-zone-row"]').length;(!e.querySelector('[data-testid="dock-status-summary"]')||w===0)&&t.push("dock-status");const v=e.querySelector('[data-testid="build-id"]')?.textContent?.trim();(!v||v==="local-dev")&&t.push("build-id");const $=I=>{if(!I)return!1;const _=I.getBoundingClientRect(),q=window.getComputedStyle(I);return _.width>80&&_.height>12&&q.visibility!=="hidden"&&q.display!=="none"&&Number.parseFloat(q.opacity||"1")>.05};for(const I of['[data-testid="batch-id"]','[data-testid="batch-attribution"]','[data-testid="item-summary"]','[data-testid="dock-status-summary"]'])$(e.querySelector(I))||t.push(`visible:${I}`);return{ready:t.length===0,missing:t,itemCount:Number.isFinite(d)?d:0,dockCount:w}}const U={dashboard:"批次看板",track:"包裹轨迹",dock:"装卸区状态"},ut=e=>new Promise(t=>setTimeout(t,e)),ht={morning:"早班",afternoon:"中班",night:"夜班"},j={planned:"计划中",sorting:"分拣中",closed:"已闭合",empty:"空批次"},F={open:"空闲",occupied:"作业中",maintenance:"检修"};function i(e){return String(e).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;")}function pt(e,t=10){return e.length<=t?e:`${e.slice(0,t)}…`}const f=et(),ft=K(),u=tt(f,ft),G=document.querySelector("#app");if(!G)throw new Error("缺少 #app 挂载节点");let h=null,p=new URLSearchParams(window.location.search).get("batch")??"",R=!1,L=0;const g=new it(f,(e,t)=>u.event(e,t??{}));g.setChartHandler(async({batchId:e})=>{if(!h)throw new Error("共享批次数据尚未就绪");const t=A(h.batches,e);if(!t)throw new Error(`未知批次 ${e}`);const a=await Z(()=>import("./dispatch-chart-DiIL2uqs.js"),[]);return u.event("chart-module-imported",{batchId:e,rendererVersion:a.CHART_RENDERER_VERSION,sourceTabId:f}),a.renderDispatchChartSvg(t)});function y(){return K()}function bt(){const e=y(),t=(a,s)=>`<a class="nav-link ${e===a?"active":""}" href="${s}" data-role="${a}">${U[a]}</a>`;return`
    <div class="app-shell">
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">拨</div>
          <div>
            <div class="brand-title">分拨中心多标签值班工作台</div>
            <div class="brand-subtitle">固定种子批次 · 真实构建产物 · 跨标签共享观测</div>
          </div>
        </div>
        <nav class="topnav" aria-label="工作台视图">
          ${t("dashboard","#/dashboard")}
          ${t("track","#/track")}
          ${t("dock","#/dock")}
        </nav>
        <div class="top-meta">
          <span class="pill">标签 <strong title="${i(f)}">${i(pt(f,14))}</strong></span>
          <span class="pill">视图 <strong>${U[e]}</strong></span>
          <span class="pill good">构建 <strong data-testid="build-id">${i(m)}</strong></span>
        </div>
      </header>
      <main class="main">
        <section class="control-bar" aria-label="批次控制">
          <div class="field">
            <label for="batch-select">当前分拨批次</label>
            <select id="batch-select" data-testid="batch-select" disabled>
              <option>正在装载批次目录…</option>
            </select>
          </div>
          <div class="field" style="min-width: 260px; flex: 1 1 260px;">
            <label>组织口径</label>
            <div class="notice info" style="padding: 9px 12px;">批次 → 包裹条目为一对多引用；空批次、相邻批次重复包裹与并列时间戳均保留。</div>
          </div>
        </section>
        <section id="critical-host" aria-live="polite">
          <article class="panel">
            <div class="panel-body">
              <span class="skeleton"><span class="spinner" aria-hidden="true"></span>正在通过跨标签 Broker 获取共享批次数据，首屏摘要即将可读…</span>
            </div>
          </article>
        </section>
        <section id="route-host"></section>
      </main>
      <footer class="footer">
        <span>TypeScript/Vite 构建标识：<code>${i(m)}</code></span>
        <span>源码指纹：<code>${i(z.slice(0,24))}</code></span>
        <span>数据种子：<code>20261210</code></span>
        <span>共享通道：BroadcastChannel + Web Locks 选举</span>
      </footer>
    </div>`}G.innerHTML=bt();const C=document.querySelector("#batch-select"),V=document.querySelector("#critical-host"),T=document.querySelector("#route-host");function J(){if(!h)return;const e=A(h.batches,p);if(!e)return;const t=lt(e),a=e.items.length===0,s=h.boundaries.duplicateBatchPairs.find(n=>n.batchIds.includes(e.batchId)),r=e.items.map(n=>`
      <tr data-testid="batch-item-row">
        <td class="mono">${i(n.packageId)}</td>
        <td class="mono">${i(n.barcode)}</td>
        <td>${i(n.destinationName)}<br><span class="mono" style="color:var(--muted)">${i(n.destinationCode)}</span></td>
        <td>${i(n.category)}<br><span style="color:var(--muted)">${i(n.serviceLevel)}</span></td>
        <td class="mono">${i(n.sortLineId)}</td>
        <td>${n.weightKg.toFixed(1)} kg</td>
      </tr>`).join(""),o=e.dockStatus.map(n=>{const d=n.capacity>0?Math.round(n.occupancy/n.capacity*100):0;return`
        <div class="dock-row ${i(n.status)}" data-testid="dock-zone-row">
          <div class="dock-name">${i(n.zoneName)} <span class="mono" style="color:var(--muted);font-size:11px">${i(n.zoneId)}</span></div>
          <span class="status-dot status-${i(n.status)}">${F[n.status]}</span>
          <div class="meter" aria-label="占用 ${d}%"><span style="width:${d}%"></span></div>
          <div class="dock-note" title="${i(n.updatedAt)}">${i(n.note)} · ${n.occupancy}/${n.capacity} · 更新 ${i(n.updatedAt.slice(11,16))}</div>
        </div>`}).join("");V.innerHTML=`
    <div class="critical-grid" data-testid="critical-overview" data-ready="true">
      <article class="panel" data-testid="attribution-panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Batch Attribution</div>
            <h2 class="panel-title">批次归属关系</h2>
          </div>
          <span class="badge status-${e.status}">${j[e.status]}</span>
        </div>
        <div class="panel-body">
          <div class="batch-hero">
            <div>
              <div class="batch-id" data-testid="batch-id">${i(e.batchId)}</div>
              <div class="batch-code">批次号 ${i(e.code)} · 计划时间 ${i(e.plannedAt)}</div>
            </div>
            <div class="badge-row">
              <span class="badge">${ht[e.attribution.shift]}</span>
              <span class="badge">${i(e.attribution.regionName)}</span>
              ${s?`<span class="badge status-sorting">重复包裹 ${i(s.packageId)}</span>`:""}
              ${a?'<span class="badge status-empty">边界：空批次</span>':""}
            </div>
            <dl class="kv-list">
              <dt>归属中心</dt>
              <dd data-testid="batch-attribution">${i(e.attribution.centerName)}（${i(e.attribution.centerId)}）</dd>
              <dt>归属线路</dt>
              <dd>${i(e.attribution.routeId)} · ${i(e.attribution.routeName)}</dd>
              <dt>值班归属</dt>
              <dd>${i(e.attribution.dutyTeam)} / 值班长 ${i(e.attribution.supervisor)}</dd>
            </dl>
          </div>
        </div>
        <div class="panel-foot">批次作为组织单位，持有本批全部条目引用；归属关系与装卸区记录随同一核心数据返回。</div>
      </article>

      <article class="panel" data-testid="item-summary">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Package Summary</div>
            <h2 class="panel-title">当前批次包裹条目摘要</h2>
          </div>
        </div>
        <div class="panel-body">
          <div class="summary-stats">
            <div class="stat"><span class="stat-value" data-testid="item-count">${e.items.length}</span><span class="stat-label">批次条目引用</span></div>
            <div class="stat"><span class="stat-value">${t.uniquePackages}</span><span class="stat-label">唯一包裹</span></div>
            <div class="stat"><span class="stat-value">${t.destinations.length}</span><span class="stat-label">目的地</span></div>
          </div>
          ${a?`<div data-testid="empty-batch-state" class="empty-state">空批次：${i(e.batchId)} 包含 0 个包裹条目；批次归属与装卸区状态仍完整可读。</div>`:`<div class="item-table-wrap">
                   <table class="data-table" aria-label="当前批次包裹条目摘要">
                     <thead><tr><th>包裹号</th><th>条码</th><th>目的地</th><th>品类/服务</th><th>分拣线</th><th>重量</th></tr></thead>
                     <tbody>${r}</tbody>
                   </table>
                 </div>`}
        </div>
        <div class="panel-foot">${a?"空批次为固定边界，不渲染伪造条目。":`摘要列出全部 ${e.items.length} 条批次引用；轨迹详情仅在检索后按需请求。`}</div>
      </article>

      <article class="panel" data-testid="dock-panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Loading / Unloading</div>
            <h2 class="panel-title">装卸区状态记录</h2>
          </div>
          <span class="pill">${e.dockStatus.length} 个区</span>
        </div>
        <div class="panel-body">
          <div class="dock-list" data-testid="dock-status-summary">${o}</div>
        </div>
        <div class="panel-foot">状态修订号 <code>${i(e.dockRevision)}</code>；刷新操作走独立交互接口。</div>
      </article>
    </div>`}function mt(){T.innerHTML=`
    <section class="route-grid single" aria-label="看板图表区">
      <article class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Lazy Chart Resource</div>
            <h2 class="panel-title">批次吞吐与月台图表</h2>
          </div>
          <span id="chart-status" class="pill warn">首屏可读后加载</span>
        </div>
        <div class="panel-body">
          <div id="chart-frame" class="chart-frame" data-testid="chart-frame">
            <span class="skeleton"><span class="spinner" aria-hidden="true"></span>图表资源未进入首屏下载，等待首屏确认后由共享 Broker 加载…</span>
          </div>
        </div>
        <div class="panel-foot">图表渲染模块为独立懒加载 chunk；同一浏览器内只由选举出的来源标签请求一次，其他标签接收共享 SVG。</div>
      </article>
    </section>`}function vt(){T.innerHTML=`
    <section class="route-grid" aria-label="包裹轨迹检索">
      <article class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Trace Search</div>
            <h2 class="panel-title">包裹轨迹检索结果</h2>
          </div>
        </div>
        <div class="panel-body">
          <form id="track-form" class="search-row" autocomplete="off">
            <label class="sr-only" for="track-package-input">包裹号</label>
            <input id="track-package-input" data-testid="track-package-input" type="text" placeholder="输入包裹号，例如 PKG-00007" value="PKG-00007" />
            <button class="button" type="submit" data-testid="track-search">查询轨迹</button>
          </form>
          <div class="chips" aria-label="边界样例">
            <button class="chip" type="button" data-package-id="PKG-00007">并列时间戳 PKG-00007</button>
            <button class="chip" type="button" data-package-id="PKG-00012">相邻重复 PKG-00012</button>
            <button class="chip" type="button" data-package-id="PKG-00001">普通包裹 PKG-00001</button>
          </div>
          <div id="track-result" data-testid="track-result" aria-live="polite" style="margin-top:12px">
            <div class="notice info">轨迹检索结果与轨迹文件不属于首屏字节；提交查询后才请求对应包裹资源。</div>
          </div>
        </div>
      </article>
      <article class="panel">
        <div class="panel-head"><h2 class="panel-title">排序与边界口径</h2></div>
        <div class="panel-body">
          <dl class="kv-list">
            <dt>排序</dt><dd>时间戳倒序；同一时间戳按事件序号倒序，保证并列结果稳定。</dd>
            <dt>空批次</dt><dd>空批次仍展示 0 条摘要、归属和装卸区记录。</dd>
            <dt>重复包裹</dt><dd>同一 packageId 可被相邻批次的不同 BatchItem 引用，轨迹按包裹号固定返回。</dd>
            <dt>验收样例</dt><dd><code>PKG-00007</code> 在 <code>${i(h?.boundaries.duplicateBatchPairs[0]?.batchIds.join(" / ")??"")}</code> 相邻出现，并含 <code>${i(h?.boundaries.tieTimestamp??"")}</code> 并列事件。</dd>
          </dl>
        </div>
      </article>
    </section>`;const e=document.querySelector("#track-form"),t=document.querySelector("#track-package-input");document.querySelector("#track-result"),e.addEventListener("submit",a=>{a.preventDefault();const s=performance.now(),r=t.value.trim();P(r,s)}),T.querySelectorAll("button.chip[data-package-id]").forEach(a=>{a.addEventListener("click",()=>{const s=performance.now(),r=a.dataset.packageId??"";t.value=r,P(r,s)})}),new URLSearchParams(window.location.search).get("autoTrack")==="1"&&P(t.value.trim(),performance.now())}function kt(){T.innerHTML=`
    <section class="route-grid single" aria-label="装卸区状态刷新">
      <article class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Dock Refresh</div>
            <h2 class="panel-title">装卸区状态交互刷新</h2>
          </div>
          <span id="dock-refresh-state" class="pill">等待刷新</span>
        </div>
        <div class="panel-body">
          <div class="search-row">
            <button id="dock-refresh" class="button" type="button" data-testid="dock-refresh">刷新当前批次装卸区状态</button>
            <span style="color:var(--muted);font-weight:700">接口：<code>/api/dock-status?batchId=...</code></span>
          </div>
          <div id="dock-refresh-result" data-testid="dock-refresh-result" style="margin-top:12px">
            <div class="notice info">首屏已渲染输入数据中的装卸区记录；点击刷新后发起独立交互请求，并逐字段核对固定种子结果。</div>
          </div>
        </div>
      </article>
    </section>`,document.querySelector("#dock-refresh").addEventListener("click",()=>{const e=performance.now();wt(e)})}function H(){const e=y();document.querySelectorAll(".nav-link").forEach(t=>{t.classList.toggle("active",t.dataset.role===e)}),e==="track"?vt():e==="dock"?kt():mt()}function gt(){h&&(C.disabled=!1,C.innerHTML=h.batches.map(e=>`<option value="${i(e.batchId)}" ${e.batchId===p?"selected":""}>${i(e.batchId)} · ${i(e.code)} · ${e.items.length} 条 · ${j[e.status]}</option>`).join(""))}async function yt(e,t){p=e,J(),H(),await E();const a=M(),s=performance.now();u.recordSample({kind:"batch-switch",tabId:f,role:y(),targetId:e,edgePerfMs:t,visiblePerfMs:s,ok:a.ready,detail:`items=${a.itemCount},dock=${a.dockCount},missing=${a.missing.join("|")}`}),a.ready||u.event("batch-switch-readability-failed",{targetBatchId:e,missing:a.missing}),y()==="dashboard"&&N({preserveStatus:!0})}C.addEventListener("change",()=>{const e=performance.now();yt(C.value,e)});async function P(e,t){const a=document.querySelector("#track-result"),s=document.querySelector("[data-testid='track-search']");if(!e){a&&(a.innerHTML='<div class="notice error">请输入包裹号后再查询。</div>');return}const r=++L;s&&(s.disabled=!0),a&&(a.innerHTML=`<div class="notice info"><span class="skeleton"><span class="spinner"></span>正在检索 ${i(e)} 的轨迹…</span></div>`);try{const o=await fetch(`/data/traces/${encodeURIComponent(e)}.json?tabId=${encodeURIComponent(f)}&seq=${r}`,{headers:{"X-Tab-Id":f},cache:"no-store"});if(!o.ok)throw new Error(`HTTP ${o.status}`);const n=await o.json();if(r!==L)return;const d=ct(n.events),l=h?.boundaries.tieEventSeqsDescending??[5,4],k=d.map((c,v)=>{const $=e===h?.boundaries.tieTimestampPackageId&&c.timestamp===h.boundaries.tieTimestamp&&l.includes(c.seq);return`
        <li class="timeline-event" data-testid="trace-event" data-seq="${c.seq}">
          <div class="timeline-time">${i(c.timestamp)}${$?`<span class="tie-flag">并列时间戳 #${v+1}</span>`:""}</div>
          <div>
            <div class="timeline-title">${i(c.eventName)} <span class="mono" style="color:var(--muted);font-size:12px">${i(c.eventCode)}</span></div>
            <div class="timeline-location">${i(c.locationName)}（${i(c.locationCode)}） · 操作员 ${i(c.operator)} · 序号 ${c.seq}</div>
          </div>
        </li>`}).join("");a&&(a.innerHTML=`
        <div class="result-meta">
          <span class="badge status-sorting" data-testid="track-result-package">${i(n.packageId)}</span>
          <span class="badge">${d.length} 条轨迹</span>
          <span class="badge">已按时间倒序 + 并列序号稳定排序</span>
        </div>
        <ol class="timeline" data-testid="track-timeline">${k}</ol>`),await E();const w=performance.now();u.recordSample({kind:"track-query",tabId:f,role:y(),targetId:e,edgePerfMs:t,visiblePerfMs:w,ok:d.length>0,detail:`events=${d.length};firstSeq=${d[0]?.seq??-1};firstTime=${d[0]?.timestamp??""}`}),u.event("track-result-rendered",{packageId:e,eventCount:d.length,firstSeq:d[0]?.seq})}catch(o){r===L&&a&&(a.innerHTML=`<div class="notice error" data-testid="track-error">轨迹查询失败：${i(o instanceof Error?o.message:String(o))}</div>`);const n=performance.now();u.recordSample({kind:"track-query",tabId:f,role:y(),targetId:e,edgePerfMs:t,visiblePerfMs:n,ok:!1,detail:o instanceof Error?o.message:String(o)})}finally{s&&(s.disabled=!1)}}async function wt(e){const t=document.querySelector("#dock-refresh-result"),a=document.querySelector("#dock-refresh-state"),s=document.querySelector("#dock-refresh");if(!h||!p)return;const r=A(h.batches,p);if(r){s&&(s.disabled=!0),a&&(a.className="pill warn",a.textContent="刷新中…"),t&&(t.innerHTML=`<div class="notice info"><span class="skeleton"><span class="spinner"></span>正在刷新 ${i(p)} 装卸区状态…</span></div>`);try{const o=await fetch(`/api/dock-status?batchId=${encodeURIComponent(p)}&tabId=${encodeURIComponent(f)}&nonce=${Date.now()}`,{headers:{"X-Tab-Id":f},cache:"no-store"});if(!o.ok)throw new Error(`HTTP ${o.status}`);const n=await o.json(),d=new Map(r.dockStatus.map(c=>[c.zoneId,c])),l=n.dockStatus.filter(c=>{const v=d.get(c.zoneId);return!v||v.status!==c.status||v.occupancy!==c.occupancy||v.capacity!==c.capacity}),k=n.dockStatus.map(c=>`
        <tr data-testid="dock-refresh-row">
          <td class="mono">${i(c.zoneId)}</td>
          <td>${i(c.zoneName)}</td>
          <td><span class="status-dot status-${i(c.status)}">${F[c.status]}</span></td>
          <td class="mono">${c.occupancy}/${c.capacity}</td>
        </tr>`).join("");t&&(t.innerHTML=`
        <div class="notice ${l.length===0?"success":"error"}" data-testid="dock-refresh-output">
          ${l.length===0?"刷新成功：返回装卸区记录与输入种子逐字段一致。":`刷新结果存在 ${l.length} 条不一致。`}
          服务端时间 ${i(n.refreshedAt)} · 修订号 ${i(n.dockRevision)}
        </div>
        <div class="item-table-wrap" style="margin-top:10px;max-height:220px">
          <table class="data-table"><thead><tr><th>区域</th><th>名称</th><th>状态</th><th>占用</th></tr></thead><tbody>${k}</tbody></table>
        </div>`),a&&(a.className=l.length===0?"pill good":"pill warn",a.textContent=l.length===0?"一致":"不一致"),await E();const w=performance.now();u.recordSample({kind:"dock-refresh",tabId:f,role:y(),targetId:p,edgePerfMs:e,visiblePerfMs:w,ok:l.length===0&&n.batchId===p,detail:`zones=${n.dockStatus.length};mismatches=${l.length};refreshedAt=${n.refreshedAt}`}),u.event("dock-refresh-rendered",{batchId:p,zones:n.dockStatus.length,mismatches:l.length})}catch(o){t&&(t.innerHTML=`<div class="notice error" data-testid="dock-refresh-error">装卸刷新失败：${i(o instanceof Error?o.message:String(o))}</div>`),a&&(a.className="pill warn",a.textContent="失败");const n=performance.now();u.recordSample({kind:"dock-refresh",tabId:f,role:y(),targetId:p,edgePerfMs:e,visiblePerfMs:n,ok:!1,detail:o instanceof Error?o.message:String(o)})}finally{s&&(s.disabled=!1)}}}async function N(e={}){if(R||y()!=="dashboard"||!h)return;R=!0;const t=document.querySelector("[data-testid='chart-frame']"),a=document.querySelector("#chart-status");!e.preserveStatus&&t&&(t.innerHTML='<span class="skeleton"><span class="spinner"></span>正在通过共享 Broker 加载图表资源…</span>'),a&&(a.className="pill warn",a.textContent="图表加载中");const s=performance.now();try{const r=await g.requestChartSvg(p);t&&(t.innerHTML=r,t.setAttribute("data-chart-ready","true")),a&&(a.className="pill good",a.textContent=`共享图表已渲染 · ${g.role==="leader"?"本标签为来源":"Broker 接收"}`),u.event("chart-visible",{batchId:p,svgBytes:new Blob([r]).size,elapsedPerfMs:performance.now()-s,brokerRole:g.role,leaderTabId:g.leaderTabId,chartRole:g.chartRole,chartLeaderTabId:g.chartLeaderTabId,localTabId:f})}catch(r){t&&(t.innerHTML=`<div class="notice error">图表加载失败：${i(r instanceof Error?r.message:String(r))}</div>`),a&&(a.className="pill warn",a.textContent="图表失败"),u.event("chart-error",{error:r instanceof Error?r.message:String(r)})}finally{R=!1}}window.addEventListener("hashchange",()=>{H(),y()==="dashboard"&&N()});async function It(){try{const e=await g.whenCore();h=e;const t=new URLSearchParams(window.location.search).get("batch");p=t&&e.batches.some(s=>s.batchId===t)?t:e.boundaries.defaultBatchId,gt(),J(),H(),await E();let a=M();for(let s=0;s<12&&!a.ready;s+=1)await ut(40),a=M();u.markFirstReadable(a),a.ready||u.event("first-readable-criteria-failed",{missing:a.missing}),u.event("bootstrap-complete",{currentBatchId:p,firstReadableMs:u.firstReadableMs,criteria:a,brokerRole:g.role,leaderTabId:g.leaderTabId}),N()}catch(e){V.innerHTML=`<div class="notice error" data-testid="bootstrap-error">工作台初始化失败：${i(e instanceof Error?e.message:String(e))}</div>`,u.event("bootstrap-fatal",{error:e instanceof Error?e.message:String(e)})}}It();export{B as C,lt as s};
