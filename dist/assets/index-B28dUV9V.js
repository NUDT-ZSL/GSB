var de=Object.defineProperty;var le=(e,t,n)=>t in e?de(e,t,{enumerable:!0,configurable:!0,writable:!0,value:n}):e[t]=n;var g=(e,t,n)=>le(e,typeof t!="symbol"?t+"":t,n);(function(){const t=document.createElement("link").relList;if(t&&t.supports&&t.supports("modulepreload"))return;for(const s of document.querySelectorAll('link[rel="modulepreload"]'))i(s);new MutationObserver(s=>{for(const a of s)if(a.type==="childList")for(const r of a.addedNodes)r.tagName==="LINK"&&r.rel==="modulepreload"&&i(r)}).observe(document,{childList:!0,subtree:!0});function n(s){const a={};return s.integrity&&(a.integrity=s.integrity),s.referrerPolicy&&(a.referrerPolicy=s.referrerPolicy),s.crossOrigin==="use-credentials"?a.credentials="include":s.crossOrigin==="anonymous"?a.credentials="omit":a.credentials="same-origin",a}function i(s){if(s.ep)return;s.ep=!0;const a=n(s);fetch(s.href,a)}})();const _={schema:"gsb-braille-build/v1",buildId:"braille-240-ab4afe4c6a-cf70d811-mxgr205n",builtAt:"2026-12-09T23:18:49.162Z",projectRoot:"/home/liang/feedback/uid42a8691e-default-1273",gitHead:"9074a15f6cf8aeef4d6c9be0d50cc6de766d7013",gitDirty:!0,dataRevision:"sample-240-60-v1",sampleFile:"public/data/batch-240/",sampleSha256:"ab4afe4c6a0abb601cdd31dd693d9c3252348b9ce19be30c51224789c88b6eb1",entryCount:240,annotationCount:60,resourceFingerprint:"cf70d811022f8fdb616ecb87c7bf45a14b3116129af1c8626bdcdd584dd47a2b",resources:[{path:"resources/fonts/FONT-PROVENANCE.txt",bytes:402,sha256:"462657bc97ce36303b390ad254146090719b60d3eebb16045f2b4204d8ffd5ee"},{path:"resources/fonts/braille-subset.woff2",bytes:3764,sha256:"ba9c79fabda9c83494b930335f2c6ad9e1abfd0a2cb65ab653bde67d716660ce"},{path:"resources/legend/dot-matrix-legend.svg",bytes:2603,sha256:"fb11dbf9e1c8a6df5ded606779feb0c9373a7ba65769ac560e282328ff02b126"},{path:"resources/legend/pagination-legend.svg",bytes:1740,sha256:"558e337af35c53029629b7484a342fc2978ac05d7f8e17b512d138cad0cbac9f"}],sourceFingerprint:"472143fb08e858c95b67deca1af8bab25a846787e32aa6c7c790d3889e6c691c"},J=2e3;class ue{constructor(){g(this,"clsRecords",[]);this.installLayoutShiftObserver()}installLayoutShiftObserver(){if(!(typeof PerformanceObserver>"u"))try{new PerformanceObserver(n=>{for(const i of n.getEntries()){const s=i,a=(s.sources??[]).map(r=>{const c=r.node;return c?c.getAttribute?.("data-row-id")||c.getAttribute?.("id")||c.className?.toString?.()||c.tagName:""}).filter(Boolean);this.clsRecords.push({startTime:i.startTime,value:s.value??0,hadRecentInput:s.hadRecentInput??!1,sources:a}),this.clsRecords.length>J&&this.clsRecords.splice(0,this.clsRecords.length-J)}}).observe({type:"layout-shift",buffered:!0})}catch{}}getClsSince(t){return this.clsRecords.filter(n=>n.startTime>=t-.01)}getCls(){return[...this.clsRecords]}}function q(e){return new Promise(t=>setTimeout(t,e))}const pe={a:1,b:3,c:9,d:25,e:17,f:11,g:27,h:19,i:10,j:26,k:5,l:7,m:13,n:29,o:21,p:15,q:31,r:23,s:14,t:30,u:37,v:39,w:58,x:45,y:61,z:53};function Y(e){return String.fromCodePoint(10240+(e&63))}function R(e){return e.map(Y).join("")}function V(e){const t=[];for(const n of e.toLowerCase()){const i=pe[n];i!==void 0&&t.push(i)}return t}function j(e=2){return new Promise(t=>{let n=e;const i=()=>{n-=1,n<=0?t():requestAnimationFrame(i)};requestAnimationFrame(i)})}const ee=[{dot:1,col:1,row:1},{dot:4,col:2,row:1},{dot:2,col:1,row:2},{dot:5,col:2,row:2},{dot:3,col:1,row:3},{dot:6,col:2,row:3}];function h(e){return e.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;")}function te(e,t,n){const i=ee.map((s,a)=>`<span class="dot${(e&1<<a)!==0?" is-on":""}" data-dot="${s.dot}" data-bit="${a}" data-cell="${t}" data-row="${h(n)}" style="grid-column:${s.col};grid-row:${s.row}"></span>`).join("");return`<span class="dot-cell" data-cell-index="${t}" data-mask="${e}" aria-hidden="true">${i}</span>`}function fe(e,t){return`<span class="dot-matrix" role="img" aria-label="六点盲文点阵">${e.map((n,i)=>te(n,i,t)).join("")}</span>`}function me(e,t){const n=[];let i=0,s=0;return t.forEach((a,r)=>{const c=e.querySelector(`.dot-cell[data-cell-index="${r}"]`);if(!c){n.push(`missing-cell:${r}`);return}ee.forEach((d,b)=>{s+=1;const w=c.querySelector(`.dot[data-dot="${d.dot}"]`);if(!w){n.push(`missing-dot:c${r}:d${d.dot}`);return}const S=(a&1<<b)!==0,C=w.classList.contains("is-on"),E=getComputedStyle(w),$=w.getBoundingClientRect(),l=$.width>=2&&$.height>=2&&E.display!=="none"&&E.visibility!=="hidden";S!==C?n.push(`class:c${r}:d${d.dot}:expected-${S?"on":"off"}`):l?i+=1:n.push(`not-rendered:c${r}:d${d.dot}`)})}),{ok:n.length===0&&i===s,verifiedDots:i,totalDots:s,mismatches:n}}function he(e,t,n){e.classList.add("dot-matrix-host"),e.innerHTML=`<span class="dot-matrix" role="img" aria-label="实时六点盲文点阵预览">${Array.from({length:t},(c,d)=>te(0,d,n)).join("")}</span>`;const i=e.querySelector(".dot-matrix"),s=Array.from(i.querySelectorAll(".dot-cell"));let a=Array.from({length:t},()=>0);return{element:i,setMasks:c=>{a=Array.from({length:t},(d,b)=>c[b]??0),s.forEach((d,b)=>{const w=a[b];d.dataset.mask=String(w),d.querySelectorAll(".dot").forEach((S,C)=>{S.classList.toggle("is-on",(w&1<<C)!==0)})})},getSignature:()=>a.map(c=>Y(c)).join("")}}class ge{constructor(t,n,i,s,a,r,c){g(this,"input");g(this,"preview");g(this,"readout");g(this,"candidateStrip");g(this,"status");g(this,"baselineCells");g(this,"baselineText");g(this,"pending",null);g(this,"lastHandlerMs",0);g(this,"lastUpdateAt",0);g(this,"handleCompositionStart",()=>{this.status.textContent="组合开始：逐格更新点阵预览"});g(this,"handleCompositionUpdate",t=>{const n=performance.now(),i=t.data??"",s=V(i);this.preview.setMasks(s),this.readout.textContent=s.length>0?R(s):i,this.lastHandlerMs=Number((performance.now()-n).toFixed(3)),this.lastUpdateAt=performance.now(),this.status.textContent=`组合更新：${i||"（空）"}`});g(this,"handleCompositionEnd",t=>{const n=t.data??"";n.trim().length>0?this.commit(n):this.cancel()});this.input=t,this.preview=n,this.readout=i,this.candidateStrip=s,this.status=a,this.baselineCells=[...r],this.baselineText=c,t.addEventListener("compositionstart",this.handleCompositionStart),t.addEventListener("compositionupdate",this.handleCompositionUpdate),t.addEventListener("compositionend",this.handleCompositionEnd)}prepare(t){this.pending=t,this.candidateStrip.dataset.state="idle",this.candidateStrip.innerHTML=""}resetBaseline(){this.input.value=this.baselineText,this.preview.setMasks(this.baselineCells),this.readout.textContent=R(this.baselineCells),this.candidateStrip.dataset.state="idle",this.candidateStrip.innerHTML="",this.status.textContent="就绪：固定当前点校行，等待组合输入"}showCandidates(t,n){this.candidateStrip.dataset.state="candidates",this.candidateStrip.innerHTML=t.map((i,s)=>`<span class="candidate-chip${s===n?" is-selected":""}" data-candidate-index="${s}">${h(i)}</span>`).join("")}commit(t){const n=this.pending?.expectedCells.length?this.pending.expectedCells:V(t);this.preview.setMasks(n),this.readout.textContent=R(n),this.status.textContent=`候选已上屏：${t}`,this.candidateStrip.dataset.state="committed",this.candidateStrip.innerHTML=`<span class="candidate-committed">上屏 ${h(t)}</span>`}cancel(){this.input.value=this.baselineText,this.preview.setMasks(this.baselineCells),this.readout.textContent=R(this.baselineCells),this.status.textContent="组合已取消：预览与图例恢复基线",this.candidateStrip.dataset.state="cancelled",this.candidateStrip.innerHTML='<span class="candidate-cancelled">已取消组合</span>'}}function be(e){if(typeof e!="object"||e===null)return!1;const t=e;return typeof t.sequenceId=="string"&&Array.isArray(t.sessions)}function N(e,t,n){e.dispatchEvent(new CompositionEvent(t,{bubbles:!0,cancelable:!0,data:n}))}function we(e,t){Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")?.set?.call(e,t),e.dispatchEvent(new InputEvent("input",{bubbles:!0,cancelable:!0,inputType:"insertText",data:t}))}function z(e){return new Promise(t=>{requestAnimationFrame(()=>{requestAnimationFrame(()=>{t(Number((performance.now()-e).toFixed(3)))})})})}function ve(e,t){return Math.max(Math.abs(t.previewTop-e.previewTop),Math.abs(t.legendTop-e.legendTop),Math.abs(t.hintTop-e.hintTop))}async function ye(e,t,n,i){if(!be(i))throw new Error("invalid IME sequence record");const s=i,a=performance.now(),r=[],c=[];for(let l=0;l<s.sessions.length;l+=1){const u=s.sessions[l];await q(u.gapBeforeMs),e.resetBaseline(),e.prepare(u),e.input.focus({preventScroll:!0});const y=n(),I=performance.now();N(e.input,"compositionstart","");let M="",T=0;const o=Array.from(u.pinyin);for(let x=0;x<o.length;x+=1){M+=o[x],await q(u.strokeIntervalMs);const H=performance.now();N(e.input,"compositionupdate",M);const W=await z(H);T=Math.max(T,W),c.push({seq:l+1,phase:"composition-update",dataLength:M.length,eventToFrameMs:W,handlerMs:e.lastHandlerMs})}e.showCandidates(u.candidates,u.chosenIndex),await q(u.candidateDwellMs);const p=performance.now();let F=0;if(u.kind==="commit"){const x=u.candidates[u.chosenIndex]??u.candidates[0]??"";we(e.input,x),N(e.input,"compositionend",x)}else e.cancel(),N(e.input,"compositionend","");const A=await z(p);F=performance.now(),await q(24);const k=n(),ie=t.getClsSince(I),oe=Number(ie.reduce((x,H)=>x+H.value,0).toFixed(6)),re=Number((Math.abs(k.activeRowTop-y.activeRowTop)+Math.abs(k.listScrollTop-y.listScrollTop)).toFixed(3)),ce=Number(ve(y,k).toFixed(3));r.push({seq:l+1,sessionId:u.id,kind:u.kind,annotationId:u.annotationId,dispatchAt:Number((p-a).toFixed(3)),terminalScreenAt:Number((F-a).toFixed(3)),responseMs:A,handlerMs:e.lastHandlerMs,updateCount:o.length,maxUpdateMs:Number(T.toFixed(3)),clsDelta:oe,rowJumpPx:re,regionShiftPx:ce,geometryBefore:y,geometryAfter:k,previewSignature:e.preview.getSignature(),restored:u.kind==="cancel"?e.preview.getSignature()===e.baselineCells.map(x=>String.fromCodePoint(10240+x)).join(""):!0})}await q(260);const d=performance.now(),b=t.getClsSince(a),w=Number(b.reduce((l,u)=>l+u.value,0).toFixed(6)),S=Number(b.filter(l=>!l.hadRecentInput).reduce((l,u)=>l+u.value,0).toFixed(6)),C=r.filter(l=>l.rowJumpPx>1).length,E=Number(Math.max(0,...r.map(l=>l.rowJumpPx)).toFixed(3)),$=Number(Math.max(0,...r.map(l=>l.regionShiftPx)).toFixed(3));return{sequenceId:s.sequenceId,interactionStart:Number(a.toFixed(3)),interactionEnd:Number(d.toFixed(3)),totalSessions:r.length,commitSessions:r.filter(l=>l.kind==="commit").length,cancelSessions:r.filter(l=>l.kind==="cancel").length,sessions:r,updateSamples:c.slice(-2e3),clsTotal:w,clsWithoutRecentInput:S,rowJumpCount:C,maxRowJumpPx:E,maxRegionShiftPx:$}}const xe=12,ne=document.getElementById("app");if(!ne)throw new Error("missing #app root");const Se=ne,P=new ue;let B=null,se=()=>{};const Ce=new Promise(e=>{se=e});try{new PerformanceObserver(t=>{for(const n of t.getEntries())n.name==="first-contentful-paint"&&(B=n.startTime,se(n.startTime))}).observe({type:"paint",buffered:!0})}catch{}const U=new Map,f={ready:!1,totalEntries:0,renderedEntries:0,chunksLoaded:0,chunksTotal:0,activeRowId:null,error:null};let m=null,L=null,D=null,K=!1,v=null;function Ee(e){return e==="reviewing"?"校中":e==="checked"?"已校":"待校"}function $e(e){Se.innerHTML=`
    <div class="app-shell" id="app-shell" data-build-id="${h(_.buildId)}">
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">⠿</div>
          <div class="brand-text">
            <h1>盲文版面预览与逐格点校</h1>
            <p class="batch-meta">
              ${h(e.batchId)} · ${h(e.dataRevision)} ·
              构建 <code>${h(_.buildId)}</code> ·
              本批 ${e.entryCount} 行条目 / ${e.annotationCount} 条注音
            </p>
          </div>
        </div>
        <div class="top-status">
          <span class="status-pill" id="font-status" data-state="loading">盲文字体计时</span>
          <span class="status-pill" id="ready-badge">加载样例</span>
        </div>
      </header>

      <main class="workspace">
        <section class="card entries-card" aria-labelledby="entries-title">
          <div class="panel-head">
            <div>
              <h2 id="entries-title">本批盲文条目</h2>
              <p class="panel-sub" id="list-progress">首块条目已渲染后继续加载剩余分片</p>
            </div>
            <div class="row-count" id="row-count">0 / ${e.entryCount}</div>
          </div>
          <div id="entry-list" class="entry-list" role="list" aria-busy="true"></div>
          <div class="list-footer" id="chunk-status">数据分片与观测记录均为本地静态资源</div>
        </section>

        <aside class="review-column" aria-label="点校输入、点阵预览、图例与分页提示">
          <section class="card current-card">
            <div class="panel-head">
              <h2>当前点校行</h2>
              <span class="badge" id="active-row-badge">—</span>
            </div>
            <div id="active-row-content" class="active-row-content"></div>
            <label class="field-label" for="annotation-input">中文输入法逐格输入注音与点位符号</label>
            <input
              id="annotation-input"
              type="text"
              autocomplete="off"
              autocapitalize="off"
              spellcheck="false"
              aria-describedby="ime-status candidate-strip"
              placeholder="聚焦后回放本地 IME 组合、候选选择或取消序列"
            />
            <div id="candidate-strip" class="candidate-strip" aria-live="polite"></div>
            <div id="ime-status" class="ime-status" aria-live="polite">等待 IME 序列回放</div>
          </section>

          <section class="card preview-card" id="preview-card">
            <div class="panel-head">
              <h2>右侧点阵预览</h2>
              <span class="badge" id="preview-signature">固定格位</span>
            </div>
            <div id="live-dot-preview" class="dot-preview"></div>
            <div id="braille-readout" class="braille-readout" aria-label="当前盲文点位字符"></div>
          </section>

          <section class="card legend-card" id="legend-card">
            <div class="panel-head">
              <h2>字体与点阵图例</h2>
              <span class="badge">首屏必要资源</span>
            </div>
            <img
              id="dot-legend-img"
              src="/resources/legend/dot-matrix-legend.svg"
              width="320"
              height="190"
              alt="六点盲文点位与明暗圆点图例：左列一、二、三，右列四、五、六"
              decoding="sync"
            />
            <div class="font-legend">
              <span class="braille-sample" aria-hidden="true">⠁⠃⠉⠙⠑⠋⠛</span>
              <span>
                <code>BrailleProof</code> WOFF2 子集覆盖 U+2800–U+283F；
                CSS 固定点阵不等待字体，字体迟到也不重建整页。
              </span>
            </div>
            <button id="btn-pagination-legend" type="button" class="lazy-button" aria-expanded="false" aria-controls="pagination-legend-slot">
              展开分页图例（仅此刻发起懒加载）
            </button>
            <div id="pagination-legend-slot" class="pagination-legend-slot" hidden></div>
          </section>

          <section class="card pager-card" id="pager-card">
            <div class="panel-head">
              <h2>分页提示</h2>
              <span class="badge" id="page-badge">—</span>
            </div>
            <p id="pagination-hint" class="pagination-hint">等待分页信息</p>
          </section>
        </aside>
      </main>

      <footer class="statusbar">
        <span id="footer-metrics">CLS 与逐事件观测缓冲已启用，记录有界</span>
        <span>${h(_.buildId)}</span>
      </footer>
    </div>
  `}function ae(e,t,n){return`
    <article class="entry-row${e.id===n?" is-active":""}" role="listitem" data-row-id="${h(e.id)}" data-row-index="${t}" tabindex="0">
      <div class="row-meta">
        <span class="row-id">${h(e.id)}</span>
        <span class="row-page">${h(e.pageId)}</span>
        <span class="row-state ${e.proofState}">${Ee(e.proofState)}</span>
      </div>
      <div class="row-body">
        <div class="mini-matrix">${fe(e.cells,e.id)}</div>
        <div class="row-text">
          <div class="source-text">${h(e.sourceText)}</div>
          <div class="braille-text" data-braille-font>${e.braille}</div>
          <div class="annotation-ref">${e.annotationId?`注音 ${h(e.annotationId)}`:"无独立注音"} · ${h(e.title)}</div>
        </div>
      </div>
    </article>
  `}function Me(e,t){const n=document.querySelector("#entry-list");if(!n||!m)return;const i=f.activeRowId??m.initialEntries[0]?.id??"",s=e.map((a,r)=>ae(a,t+r,i)).join("");n.insertAdjacentHTML("beforeend",s);for(const a of e)U.set(a.id,a);f.renderedEntries+=e.length,O()}function O(){const e=document.querySelector("#row-count"),t=document.querySelector("#list-progress"),n=document.querySelector("#chunk-status");e&&m&&(e.textContent=`${f.renderedEntries} / ${m.entryCount}`),t&&(t.textContent=f.ready?`全部 ${m?.entryCount??f.totalEntries} 行已渲染，当前行保持固定`:`已渲染 ${f.renderedEntries} 行；分片 ${f.chunksLoaded}/${f.chunksTotal}`),n&&(n.textContent=f.ready?`数据分片 ${f.chunksTotal}/${f.chunksTotal} 完成 · IME 与 CLS 记录写入本机 artifacts`:"首块先呈现；其余分片按固定格位追加，不重置当前行")}function G(){const e=i=>document.querySelector(i)?.getBoundingClientRect()??null,t=document.querySelector(".entry-row.is-active"),n=document.querySelector("#entry-list");return{at:Number(performance.now().toFixed(3)),activeRowTop:Number((t?.getBoundingClientRect().top??0).toFixed(3)),activeRowBottom:Number((t?.getBoundingClientRect().bottom??0).toFixed(3)),listScrollTop:Number((n?.scrollTop??0).toFixed(3)),previewTop:Number((e("#preview-card")?.top??0).toFixed(3)),legendTop:Number((e("#legend-card")?.top??0).toFixed(3)),hintTop:Number((e("#pager-card")?.top??0).toFixed(3))}}function X(e){f.activeRowId=e.id,document.querySelectorAll(".entry-row.is-active").forEach(d=>d.classList.remove("is-active")),document.querySelector(`.entry-row[data-row-id="${CSS.escape(e.id)}"]`)?.classList.add("is-active");const t=document.querySelector("#active-row-badge");t&&(t.textContent=`${e.id} · ${e.pageId}`);const n=document.querySelector("#active-row-content");if(n&&(n.innerHTML=`
      <div class="active-meta">
        <span><strong>${h(e.id)}</strong></span>
        <span>${h(e.pageId)} 第 ${e.rowInPage} 格</span>
        <span>修订 ${h(e.revisionCode)}</span>
        <span>掩码 ${e.cells.join("·")}</span>
      </div>
      <p class="active-source">${h(e.sourceText)}</p>
    `),L){L.setMasks(e.cells);const d=document.querySelector("#braille-readout");d&&(d.textContent=R(e.cells));const b=document.querySelector("#preview-signature");b&&(b.textContent=L.getSignature())}const i=m?.annotations.find(d=>d.rowId===e.id),s=document.querySelector("#annotation-input");s&&(s.value=i?.hanzi??"");const a=m?.pages.find(d=>d.pageNumber===e.pageNumber),r=document.querySelector("#pagination-hint"),c=document.querySelector("#page-badge");r&&(r.textContent=`${a?.hint??e.pageId}；当前点校行 ${e.id}，输入更新只刷新右侧固定格位预览。`),c&&(c.textContent=a?`${a.pageNumber}/${a.totalPages}`:e.pageId)}async function Z(){const e=document.querySelector("#btn-pagination-legend"),t=document.querySelector("#pagination-legend-slot");if(!e||!t)return{requestedAt:0,complete:!1,naturalWidth:0};const n=t.querySelector("img");if(K&&n)return{requestedAt:0,complete:n.complete,naturalWidth:n.naturalWidth};const i=performance.now();e.disabled=!0,e.textContent="分页图例加载中…",t.hidden=!1;const s=document.createElement("img");return s.src="/resources/legend/pagination-legend.svg",s.alt="分页与校次图例：当前校次、普通条目、分页边界和修订标记",s.width=560,s.height=150,t.appendChild(s),await s.decode().catch(()=>new Promise(a=>{s.addEventListener("load",()=>a(),{once:!0}),s.addEventListener("error",()=>a(),{once:!0})})),K=!0,e.setAttribute("aria-expanded","true"),e.textContent="分页图例已展开（懒加载资源已发起）",{requestedAt:Number(i.toFixed(3)),complete:s.complete,naturalWidth:s.naturalWidth}}function Q(e,t){const n=document.querySelector("#font-status");n&&(e!==null?(n.classList.add("is-good"),n.dataset.state="effective",n.textContent=`盲文字体生效 ${Math.round(e-t)}ms 内`):document.fonts?.check('20px "BrailleProof"',"⠿")?(n.classList.add("is-good"),n.dataset.state="check-true",n.textContent="盲文字体检查通过"):(n.dataset.state="loading",n.textContent="盲文字体加载中（点阵不依赖）"))}async function Le(){const e=performance.now();let t=null;const n=typeof document.fonts<"u"?document.fonts.load('20px "BrailleProof"',"⠿").then(()=>{const o=performance.now();if(t=o,Q(o,e),v){v.fontEffectiveAt=Number(o.toFixed(3));const p=v.firstContentfulPaintMs;v.unstyledWindowMs=p===null?null:Number(Math.max(0,o-p).toFixed(3)),window.__BRAILLE_FIRST__={...v}}return o}).catch(()=>null):Promise.resolve(null),s=new URLSearchParams(location.search).get("batch")??"/data/batch-240/index.json",a=new URL(s,location.origin),r=await fetch(a,{cache:"no-store"});if(!r.ok)throw new Error(`batch fetch failed: ${r.status} ${a.pathname}`);m=await r.json(),f.totalEntries=m.entryCount,f.chunksTotal=m.chunkFiles.length,$e(m),Q(t,e);const c=m.initialEntries[0];if(!c)throw new Error("batch has no initial entries");f.activeRowId=c.id;for(const o of m.initialEntries)U.set(o.id,o);f.renderedEntries=m.initialEntries.length;const d=document.querySelector("#entry-list");if(!d)throw new Error("missing entry list");d.insertAdjacentHTML("beforeend",m.initialEntries.map((o,p)=>ae(o,p,c.id)).join("")),O();const b=document.querySelector("#live-dot-preview"),w=document.querySelector("#braille-readout"),S=document.querySelector("#candidate-strip"),C=document.querySelector("#ime-status"),E=document.querySelector("#annotation-input");if(!b||!w||!S||!C||!E)throw new Error("missing IME or preview elements");L=he(b,xe,c.id),L.setMasks(c.cells),w.textContent=R(c.cells);const $=document.querySelector("#preview-signature");$&&($.textContent=L.getSignature()),X(c),D=new ge(E,L,w,S,C,c.cells,E.value);const l={getFirstMarker:()=>window.__BRAILLE_FIRST__??null,getReady:()=>({...f}),getClsSince:o=>P.getClsSince(o),getCls:()=>P.getCls(),snapshotGeometry:G,runImeSequence:o=>D?ye(D,P,G,o):Promise.reject(new Error("IME controller is not ready")),loadPaginationLegend:Z,selectRow:o=>{const p=U.get(o);p&&X(p)},getBuildInfo:()=>_};window.__BRAILLE_APP__=l,d.addEventListener("click",o=>{const p=o.target.closest(".entry-row");p?.dataset.rowId&&l.selectRow(p.dataset.rowId)}),d.addEventListener("keydown",o=>{if(o.key!=="Enter"&&o.key!==" ")return;const p=o.target.closest(".entry-row");p?.dataset.rowId&&(o.preventDefault(),l.selectRow(p.dataset.rowId))}),document.querySelector("#btn-pagination-legend")?.addEventListener("click",()=>{Z()}),await j(2);const u=document.querySelector('.entry-row[data-row-index="0"]'),y=u?me(u,c.cells):{ok:!1,verifiedDots:0,totalDots:c.cells.length*6,mismatches:["missing-first-row"]};if(await j(1),B===null){const p=performance.getEntriesByType("paint").find(F=>F.name==="first-contentful-paint");p&&(B=Number(p.startTime.toFixed(3)))}const I=B;v={navigationStartMs:0,firstContentfulPaintMs:I===null?null:Number(I.toFixed(3)),firstVisibleFrameMs:Number(performance.now().toFixed(3)),firstCorrectDotMs:Number(performance.now().toFixed(3)),fontLoadCalledAt:Number(e.toFixed(3)),fontEffectiveAt:t,fontCheckAtFirstCorrect:document.fonts?.check('20px "BrailleProof"',"⠿")??!1,unstyledWindowMs:t!==null&&I!==null?Number(Math.max(0,t-I).toFixed(3)):null,verifiedDots:y.verifiedDots,verificationOk:y.ok,mismatches:y.mismatches},window.__BRAILLE_FIRST__={...v},y.ok||console.error("[braille] first entry matrix verification failed",y.mismatches),Ce.then(o=>{v&&(v.firstContentfulPaintMs=Number(o.toFixed(3)),v.fontEffectiveAt!==null&&(v.unstyledWindowMs=Number(Math.max(0,v.fontEffectiveAt-o).toFixed(3))),window.__BRAILLE_FIRST__={...v})});for(let o=0;o<m.chunkFiles.length;o+=1){const p=m.chunkFiles[o],F=new URL(p,a).toString(),A=await fetch(F,{cache:"no-store"});if(!A.ok)throw new Error(`chunk fetch failed: ${A.status} ${p}`);const k=await A.json();Me(k.entries,f.renderedEntries),f.chunksLoaded=o+1,O(),await j(1)}f.ready=!0;const M=document.querySelector("#ready-badge");M&&(M.classList.add("is-good"),M.textContent=`${m.entryCount} 行全部就绪`),d&&d.setAttribute("aria-busy","false"),O();const T=document.querySelector("#footer-metrics");T&&(T.textContent=`已渲染 ${document.querySelectorAll(".entry-row").length} 行；CLS 缓冲 ${P.getCls().length} 条；当前行位置保持稳定`),await n}Le().catch(e=>{f.error=e instanceof Error?e.message:String(e);const t=document.getElementById("ready-badge");t&&(t.textContent="样例加载失败",t.style.color="#991b1b");const n=document.getElementById("ime-status");n&&(n.textContent=`加载错误：${f.error}`),console.error("[braille] bootstrap failed",e)});
