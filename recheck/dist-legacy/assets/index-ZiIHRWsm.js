(function(){const t=document.createElement("link").relList;if(t&&t.supports&&t.supports("modulepreload"))return;for(const i of document.querySelectorAll('link[rel="modulepreload"]'))a(i);new MutationObserver(i=>{for(const s of i)if(s.type==="childList")for(const u of s.addedNodes)u.tagName==="LINK"&&u.rel==="modulepreload"&&a(u)}).observe(document,{childList:!0,subtree:!0});function o(i){const s={};return i.integrity&&(s.integrity=i.integrity),i.referrerPolicy&&(s.referrerPolicy=i.referrerPolicy),i.crossOrigin==="use-credentials"?s.credentials="include":i.crossOrigin==="anonymous"?s.credentials="omit":s.credentials="same-origin",s}function a(i){if(i.ep)return;i.ep=!0;const s=o(i);fetch(i.href,s)}})();const m="legacy",z={"page-switch":"切换版面页","line-spacing":"修改行距",indent:"修改缩进",control:"控件聚焦与状态切换"},c=new URLSearchParams(window.location.search),Q=c.get("scale")||"p600",P=Number(c.get("page")||"1"),n={scale:Q,pageNo:P>0?P:1,spacing:b(Number(c.get("spacing")||"125"),100,200),indent:b(Number(c.get("indent")||"0"),0,8),texture:c.get("texture")!=="0",contrast:c.get("contrast")==="1",braille:c.get("braille")!=="0",readingIndex:Math.max(0,Number(c.get("row")||"0")),index:null,page:null,full:null},d={ready:null,cls:[],ops:[],lastOp:null};window.__GSB_METRICS__=d;window.__GSB_READY__={ready:!1};window.__GSB_INDEX_READY__=!1;function b(e,t,o){return Number.isFinite(e)?Math.min(o,Math.max(t,e)):t}function Z(e){return String(e).padStart(4,"0")}function l(e){return e.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;")}function r(e){const t=document.getElementById(e);if(!t)throw new Error(`missing element #${e}`);return t}const ee=r("app");ee.innerHTML=`
  <header class="app-header">
    <div>
      <h1>盲文版面预览</h1>
      <p class="build-line" id="build-line">正在加载构建信息…</p>
    </div>
    <div class="env-badge" id="env-badge">Chromium 实测档位</div>
  </header>

  <section class="control-panel" aria-label="版面与排版控制">
    <fieldset class="control-group">
      <legend>版面页切换</legend>
      <div class="control-row">
        <button type="button" id="page-first" data-control-id="page-first">首页</button>
        <button type="button" id="page-prev" data-control-id="page-prev">← 上一页</button>
        <label class="field">
          <span>版面页</span>
          <select id="page-select" data-control-id="page-select" aria-label="版面页选择"></select>
        </label>
        <button type="button" id="page-next" data-control-id="page-next">下一页 →</button>
        <button type="button" id="page-last" data-control-id="page-last">末页</button>
      </div>
      <div class="control-row">
        <label class="field">
          <span>跳转页码</span>
          <input id="page-jump" data-control-id="page-jump" type="number" min="1" max="600" step="1" value="1" aria-label="跳转到指定版面页页码" />
        </label>
        <button type="button" id="page-jump-go" data-control-id="page-jump-go">跳转</button>
      </div>
    </fieldset>

    <fieldset class="control-group">
      <legend>行距与缩进调整</legend>
      <label class="slider-field">
        <span>行距</span>
        <input id="spacing" data-control-id="spacing" type="range" min="100" max="200" step="1" value="125" aria-label="行距" aria-valuetext="1.25 倍" />
        <output id="spacing-output">1.25×</output>
      </label>
      <div class="preset-row">
        <button type="button" id="spacing-compact" data-control-id="spacing-compact" aria-pressed="false">紧凑</button>
        <button type="button" id="spacing-standard" data-control-id="spacing-standard" aria-pressed="true">标准</button>
        <button type="button" id="spacing-loose" data-control-id="spacing-loose" aria-pressed="false">宽松</button>
      </div>
      <label class="slider-field" style="margin-top:10px">
        <span>首行缩进</span>
        <input id="indent" data-control-id="indent" type="range" min="0" max="8" step="1" value="0" aria-label="首行缩进" aria-valuetext="0 字符" />
        <output id="indent-output">0 字符</output>
      </label>
      <div class="control-row" style="margin-top:8px">
        <button type="button" id="indent-dec" data-control-id="indent-dec" aria-label="减少缩进">−</button>
        <button type="button" id="indent-inc" data-control-id="indent-inc" aria-label="增加缩进">＋</button>
      </div>
    </fieldset>

    <fieldset class="control-group">
      <legend>显示选项</legend>
      <div class="control-row" style="flex-direction:column;align-items:stretch;gap:8px">
        <button type="button" class="switch" id="toggle-texture" data-control-id="toggle-texture" role="switch" aria-checked="true">
          <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
          <span class="switch-text">点阵贴图</span>
        </button>
        <button type="button" class="switch" id="toggle-contrast" data-control-id="toggle-contrast" role="switch" aria-checked="false">
          <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
          <span class="switch-text">高对比点阵</span>
        </button>
        <button type="button" class="switch" id="toggle-braille" data-control-id="toggle-braille" role="switch" aria-checked="true">
          <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
          <span class="switch-text">盲文文字资源</span>
        </button>
      </div>
      <div class="reading-row" style="margin-top:10px">
        <button type="button" id="row-prev" data-control-id="row-prev">上一阅读行</button>
        <button type="button" id="row-next" data-control-id="row-next">下一阅读行</button>
      </div>
    </fieldset>
  </section>

  <main class="workspace">
    <section id="preview-region" data-control-id="preview-region" class="preview-region" role="region" aria-label="盲文版面预览">
      <div id="preview-scroll" class="preview-scroll">
        <div id="rows-container" class="rows"></div>
        <div id="empty-state" class="empty-state" hidden>
          <div>
            <strong>空版面</strong>
            当前版面页没有点阵行；这是有效空态，不是空白加载失败。
          </div>
        </div>
      </div>
      <div class="preview-hud">
        <span id="preview-status">等待版面数据</span>
        <span id="visible-count">可见行 0/0</span>
        <span id="cls-count">CLS 0</span>
        <span id="build-id-hud">${m}</span>
      </div>
    </section>

    <aside class="resource-panel" aria-label="盲文文字资源详情">
      <h2>当前阅读行资源</h2>
      <div id="resource-detail"></div>
      <details>
        <summary>本页盲文文字资源清单</summary>
        <div id="resource-list" class="resource-list" style="margin-top:8px"></div>
      </details>
    </aside>
  </main>

  <div id="live-status" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></div>
`;const te=r("build-line"),ne=r("env-badge"),h=r("page-select"),g=r("page-jump"),S=r("spacing"),A=r("indent"),ae=r("spacing-output"),ie=r("indent-output"),T=r("spacing-compact"),j=r("spacing-standard"),D=r("spacing-loose"),F=r("indent-dec"),H=r("indent-inc"),q=r("toggle-texture"),G=r("toggle-contrast"),U=r("toggle-braille"),v=r("rows-container"),oe=r("empty-state"),x=r("preview-scroll"),se=r("preview-region"),re=r("preview-status"),le=r("visible-count"),W=r("cls-count"),O=r("resource-detail"),L=r("resource-list"),Y=r("live-status"),E=new Map;function f(e){Y.textContent=e}function V(e){const t=e;let o=e.getAttribute("aria-label")||"";if(!o){const i=e.getAttribute("aria-labelledby");i&&(o=i.split(/\s+/).map(s=>document.getElementById(s)?.textContent?.trim()||"").filter(Boolean).join(" "))}o||(o=(e.textContent||"").replace(/\s+/g," ").trim());const a=e;return{controlId:e.getAttribute("data-control-id")||e.id||"unknown",tag:e.tagName.toLowerCase(),role:e.getAttribute("role"),name:o,value:"value"in a?String(a.value??""):null,valueText:e.getAttribute("aria-valuetext"),checked:e.getAttribute("aria-checked")!==null?e.getAttribute("aria-checked")==="true":"checked"in a?!!a.checked:null,pressed:e.getAttribute("aria-pressed")!==null?e.getAttribute("aria-pressed")==="true":null,selected:e.getAttribute("aria-selected")==="true"||e.selected===!0,focused:document.activeElement===t,disabled:!!e.disabled||e.getAttribute("aria-disabled")==="true",visible:!!(t.offsetWidth||t.offsetHeight||t.getClientRects().length)}}function ce(){return Array.from(document.querySelectorAll("[data-control-id]")).map(V)}function N(){const e=x.getBoundingClientRect(),t=Math.max(e.top,0),o=Math.min(e.bottom,window.innerHeight);return Array.from(v.querySelectorAll(".braille-row")).map(a=>{const i=a.getBoundingClientRect(),s=i.width>0&&i.height>0&&i.bottom>t+1&&i.top<o-1;return{id:a.dataset.rowId||"",signature:a.dataset.signature||"",visible:s}}).filter(a=>a.visible)}function de(){return N().map(e=>e.signature)}function ue(e){return`<span class="cell" aria-hidden="true">${[0,3,1,4,2,5].map(a=>`<span class="dot ${e&1<<a?"is-on":""}"></span>`).join("")}</span>`}function _(e){v.innerHTML=e.rows.map(t=>`
      <article class="braille-row" data-row-id="${l(t.id)}" data-signature="${l(t.signature)}" data-region="braille-row">
        <div class="row-meta">
          <span class="row-id">${l(t.id)}</span>
          <span class="row-braille-text" aria-hidden="true">${l(t.braille)}</span>
        </div>
        <div class="cells" data-region="dot-cells">${t.cells.map(ue).join("")}</div>
        <span class="row-accessible-text">盲文点阵行 ${l(t.id)}，盲文文字资源 ${l(t.brailleResourceId)}：${l(t.text)}</span>
        <span class="row-resource sr-only">${l(t.brailleResourceId)} · ${l(t.text)}</span>
      </article>`).join(""),oe.hidden=e.rowCount>0,v.hidden=e.rowCount===0}function R(e){if(!e){O.innerHTML='<div class="resource-card"><strong>空版面</strong><p>当前页没有盲文文字资源条目。</p></div>',L.innerHTML="";return}O.innerHTML=`
    <div class="resource-card">
      <strong>${l(e.brailleResourceId)}</strong>
      <code>${l(e.id)}</code>
      <div class="braille-large" aria-hidden="true">${l(e.braille)}</div>
      <div>${l(e.text)}</div>
    </div>`,L.innerHTML=E.get(n.pageNo)?.rows.map((t,o)=>`<button type="button" data-row-index="${o}"><span>${l(t.id)}</span><span>${l(t.braille)}</span></button>`).join("")||"",L.querySelectorAll("button[data-row-index]").forEach(t=>{t.addEventListener("click",()=>w(Number(t.dataset.rowIndex)))})}function w(e,t={}){const o=n.page;if(!o||o.rowCount===0){n.readingIndex=0,R(null);return}n.readingIndex=b(e,0,o.rowCount-1);const a=Array.from(v.querySelectorAll(".braille-row"));a.forEach((s,u)=>s.classList.toggle("is-reading",u===n.readingIndex));const i=a[n.readingIndex];t.scroll!==!1&&i&&i.scrollIntoView({block:"nearest",inline:"nearest"}),R(o.rows[n.readingIndex]),t.announce!==!1&&f(`当前阅读第 ${n.pageNo} 页第 ${n.readingIndex+1}/${o.rowCount} 行`),I()}function y(){document.documentElement.style.setProperty("--spacing-value",String(n.spacing)),v.style.setProperty("--row-gap",`${2+(n.spacing-100)*.12}px`),document.body.classList.toggle("texture-on",n.texture),document.body.classList.toggle("high-contrast",n.contrast),document.body.classList.toggle("braille-off",!n.braille)}function I(){const e=n.index,t=n.page;if(!e||!t)return;const o=N().length;h.value=String(n.pageNo),h.setAttribute("aria-label",`版面页选择，当前第 ${n.pageNo} 页，共 ${e.pageCount} 页，${t.pageId}，修订标记 ${t.revision}`),g.value=String(n.pageNo),g.max=String(e.pageCount),g.setAttribute("aria-label",`跳转到指定版面页页码，当前第 ${n.pageNo} 页，共 ${e.pageCount} 页`),S.value=String(n.spacing),S.setAttribute("aria-valuetext",`${(n.spacing/100).toFixed(2)} 倍`),ae.textContent=`${(n.spacing/100).toFixed(2)}×`,T.setAttribute("aria-pressed",String(n.spacing===100)),j.setAttribute("aria-pressed",String(n.spacing===125)),D.setAttribute("aria-pressed",String(n.spacing===150)),A.value=String(n.indent),A.setAttribute("aria-valuetext",`${n.indent} 字符`),ie.textContent=`${n.indent} 字符`,F.disabled=n.indent<=0,H.disabled=n.indent>=8,q.setAttribute("aria-checked",String(n.texture)),G.setAttribute("aria-checked",String(n.contrast)),U.setAttribute("aria-checked",String(n.braille)),se.setAttribute("aria-label",`盲文版面预览：第 ${n.pageNo}/${e.pageCount} 页，版面 ${t.pageId}，修订标记 ${t.revision}，本页 ${t.rowCount} 个点阵行、每行 24 个单元，当前阅读第 ${Math.min(n.readingIndex+1,Math.max(t.rowCount,1))}/${Math.max(t.rowCount,1)} 行`),re.textContent=`${t.pageId} · ${t.revision} · 可见 ${o}/${t.rowCount} 行`,le.textContent=`可见点阵行 ${o}/${t.rowCount}（阈值 ${Math.ceil(t.rowCount/2)}）`,W.textContent=`CLS ${d.cls.reduce((a,i)=>a+i.value,0).toFixed(4)}`}async function M(e){const t=E.get(e);if(t)return t;const o=await fetch(`/data/${n.scale}/pages/P-${Z(e)}.json`,{cache:"no-store"});if(!o.ok)throw new Error(`page request failed ${o.status}`);const a=await o.json();return E.set(e,a),a}async function pe(){const e=[];e.push(fetch(`/data/${n.scale}/full.json`,{cache:"no-store"}).then(t=>t.json()).then(t=>{n.full=t}));try{const t=new FontFace("BrailleFull","url(/resources/fonts/braille-full.ttf)",{display:"swap"});e.push(t.load().then(o=>document.fonts.add(o)))}catch{}for(let t=0;t<12;t+=1){const o=`/resources/textures/legacy/tex-${String(t).padStart(2,"0")}.png`;e.push(new Promise((a,i)=>{const s=new Image;s.onload=()=>a(!0),s.onerror=i,s.src=o}))}e.push(new Promise((t,o)=>{const a=new Image;a.onload=()=>t(!0),a.onerror=o,a.src="/resources/textures/dot-on@2x.png"}),new Promise((t,o)=>{const a=new Image;a.onload=()=>t(!0),a.onerror=o,a.src="/resources/textures/dot-off@2x.png"})),await Promise.allSettled(e)}async function $(e,t,o,a={}){const i=window.__GSB_CURRENT_STEP__,s={stepId:i?.stepId||`AUTO-${d.ops.length+1}`,group:i?.group||e,phaseLabel:z[i?.group||e]||e,note:i?.note||t,profile:m,inputAt:performance.now(),costSplitMs:{load:0,layout:0,axApp:0,axDefer:a.deferAxMs||0}},u=performance.now();await o(s),s.costSplitMs.layout=performance.now()-u,a.deferAxMs&&a.deferAxMs>0&&await new Promise(K=>setTimeout(K,a.deferAxMs));const J=performance.now();return I(),s.costSplitMs.axApp=performance.now()-J,d.ops.push(s),d.lastOp=s,s}async function p(e,t){return $("page-switch",t,async o=>{const a=b(e,1,n.index?.pageCount||600);n.pageNo=a;const i=performance.now();n.full?.pages[a-1]?n.page=n.full.pages[a-1]:n.page=await M(a),o.costSplitMs.load=performance.now()-i,n.readingIndex=Math.min(n.readingIndex,Math.max(0,n.page.rowCount-1)),y(),_(n.page),n.readingIndex=0,x.scrollTop=0,w(n.readingIndex,{scroll:!1,announce:!1}),f(`已切换到第 ${a} 页 ${n.page.pageId}，修订标记 ${n.page.revision}`)},{deferAxMs:170})}function C(e,t){return $("line-spacing",t,()=>{n.spacing=b(Math.round(e),100,200),y(),n.page&&(_(n.page),w(n.readingIndex,{scroll:!1,announce:!1})),x.offsetHeight,f(`行距已调整为 ${(n.spacing/100).toFixed(2)} 倍`)})}function k(e,t){return $("indent",t,()=>{n.indent=b(Math.round(e),0,8),y(),n.page&&(_(n.page),w(n.readingIndex,{scroll:!1,announce:!1})),x.offsetHeight,f(`首行缩进已调整为 ${n.indent} 字符`)})}function B(e,t){return $("control",t,()=>{n[e]=!n[e],y(),e==="braille"&&n.page&&R(n.page.rows[n.readingIndex]||null),f(`${t}：${n[e]?"开启":"关闭"}`)})}function X(e,t){return $("control",t,()=>{w(n.readingIndex+e)})}h.addEventListener("change",()=>void p(Number(h.value),"下拉选择版面页"));g.addEventListener("keydown",e=>{e.key==="Enter"&&p(Number(g.value),"回车跳转版面页")});r("page-first").addEventListener("click",()=>void p(1,"点击首页"));r("page-prev").addEventListener("click",()=>void p(n.pageNo-1,"点击上一页"));r("page-next").addEventListener("click",()=>void p(n.pageNo+1,"点击下一页"));r("page-last").addEventListener("click",()=>void p(n.index?.pageCount||600,"点击末页"));r("page-jump-go").addEventListener("click",()=>void p(Number(g.value),"点击跳转"));S.addEventListener("input",()=>void C(Number(S.value),"拖动或键盘调整行距"));T.addEventListener("click",()=>void C(100,"选择紧凑行距"));j.addEventListener("click",()=>void C(125,"选择标准行距"));D.addEventListener("click",()=>void C(150,"选择宽松行距"));A.addEventListener("input",()=>void k(Number(A.value),"拖动或键盘调整缩进"));F.addEventListener("click",()=>void k(n.indent-1,"减少缩进"));H.addEventListener("click",()=>void k(n.indent+1,"增加缩进"));q.addEventListener("click",()=>void B("texture","点阵贴图"));G.addEventListener("click",()=>void B("contrast","高对比点阵"));U.addEventListener("click",()=>void B("braille","盲文文字资源"));r("row-prev").addEventListener("click",()=>void X(-1,"上一阅读行"));r("row-next").addEventListener("click",()=>void X(1,"下一阅读行"));try{new PerformanceObserver(t=>{for(const o of t.getEntries()){const a=o;d.cls.push({startTime:o.startTime,value:a.value,hadRecentInput:!!a.hadRecentInput,sources:(a.sources||[]).map(i=>i.node?.dataset.region||i.node?.className||i.node?.nodeName||"unknown")}),W.textContent=`CLS ${d.cls.reduce((i,s)=>i+s.value,0).toFixed(4)}`}}).observe({type:"layout-shift",buffered:!0})}catch{}window.__GSB_API__={descriptor:e=>{const t=document.querySelector(`[data-control-id="${e}"]`);return t?V(t):null},allDescriptors:ce,visibleRowSignatures:de,allRowSignatures:()=>Array.from(v.querySelectorAll(".braille-row")).map(e=>e.dataset.signature||""),prefetchPages:async e=>{for(const t of e)await M(t)},setStep:e=>{window.__GSB_CURRENT_STEP__=e},resetScroll:()=>{x.scrollTop=0}};async function ge(){let e={};try{e=await(await fetch("/build-info.json",{cache:"no-store"})).json()}catch{e={buildId:"build-info-missing",profile:m}}te.textContent=`${e.buildId||"unknown-build"} · ${e.profile||m} · 数据 ${e.dataRevision||c.get("revision")||"local-batch"}`,ne.textContent=window.innerWidth<700?`窄屏辅助档 · ${window.innerWidth}px · DPR ${window.devicePixelRatio}`:`排版员桌面档 · ${window.innerWidth}px · DPR ${window.devicePixelRatio}`;const t=await M(n.pageNo);n.page=t,n.pageNo=t.pageNo;const o=i=>{n.index=i,h.innerHTML=i.pages.map(s=>`<option value="${s.pageNo}">第 ${s.pageNo} 页 · ${s.pageId} · ${s.revision}</option>`).join(""),window.__GSB_INDEX_READY__=!0,I()};{const i=await fetch(`/data/${n.scale}/index.json`,{cache:"no-store"}).then(s=>s.json());o(i),await pe()}y(),_(t),w(n.readingIndex,{scroll:!1,announce:!1}),I(),await new Promise(i=>requestAnimationFrame(()=>requestAnimationFrame(()=>i(null))));const a=N().length;d.ready={ready:!0,atMs:performance.now(),profile:m,scale:n.scale,pageId:t.pageId,revision:t.revision,totalRows:t.rowCount,visibleRows:a,requiredRows:Math.ceil(t.rowCount/2)},window.__GSB_READY__=d.ready,f(`盲文版面已可见：${t.pageId}，${a}/${t.rowCount} 行`)}ge().catch(e=>{console.error("GSB_BOOT_ERROR",e),Y.textContent=`版面加载失败：${e instanceof Error?e.message:String(e)}`,window.__GSB_BOOT_ERROR__=String(e)});
