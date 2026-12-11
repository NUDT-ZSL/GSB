export interface AppElements {
  app: HTMLElement;
  exhibit: HTMLElement;
  heroStage: HTMLElement;
  heroImage: HTMLImageElement;
  heroFallback: HTMLElement;
  lineStage: HTMLElement;
  lineImage: HTMLImageElement;
  lineFallback: HTMLElement;
  title: HTMLElement;
  accession: HTMLElement;
  description: HTMLElement;
  eraTags: HTMLUListElement;
  eraEmpty: HTMLElement;
  counterCurrent: HTMLElement;
  counterTotal: HTMLElement;
  progress: HTMLElement;
  previous: HTMLButtonElement;
  next: HTMLButtonElement;
  zoomLayer: HTMLElement;
  zoomViewport: HTMLElement;
  zoomImage: HTMLImageElement;
  zoomClose: HTMLButtonElement;
  liveRegion: HTMLElement;
}

export function buildShell(root: HTMLElement): AppElements {
  root.innerHTML = `
    <div class="app-shell">
      <header class="topbar">
        <a class="brand" href="#" aria-label="县博物馆数字展签首页">
          <span class="brand-mark" aria-hidden="true">博</span>
          <span>
            <strong>县博物馆</strong>
            <small>馆藏数字展签</small>
          </span>
        </a>
        <div class="topbar-center" aria-hidden="true">
          <span></span><span></span><span></span>
        </div>
        <div class="counter" aria-label="展项序号">
          <span id="counter-current">—</span>
          <i>/</i>
          <span id="counter-total">—</span>
        </div>
      </header>

      <section id="exhibit" class="exhibit" aria-live="polite" data-ready="false">
        <div class="visual-column">
          <div class="hero-frame">
            <div class="frame-corner frame-corner-tl" aria-hidden="true"></div>
            <div class="frame-corner frame-corner-tr" aria-hidden="true"></div>
            <div class="frame-corner frame-corner-bl" aria-hidden="true"></div>
            <div class="frame-corner frame-corner-br" aria-hidden="true"></div>
            <div id="hero-stage" class="hero-stage is-loading">
              <div class="skeleton" aria-hidden="true"></div>
              <img id="hero-image" alt="" draggable="false" decoding="async" />
              <div id="hero-fallback" class="media-fallback" hidden>
                <span class="fallback-icon" aria-hidden="true">◇</span>
                <strong>文物图像暂不可用</strong>
                <small>其他展签内容仍可正常浏览</small>
              </div>
              <div class="zoom-hint" aria-hidden="true">
                <span>双击</span>
                <small>查看纹饰</small>
              </div>
            </div>
          </div>
          <div class="visual-actions">
            <button id="previous" class="nav-button" type="button" aria-label="上一件文物">
              <span aria-hidden="true">←</span><b>上一件</b>
            </button>
            <div class="progress-track" aria-hidden="true"><span id="progress"></span></div>
            <button id="next" class="nav-button" type="button" aria-label="下一件文物">
              <b>下一件</b><span aria-hidden="true">→</span>
            </button>
          </div>
        </div>

        <article class="label-column">
          <div class="label-heading">
            <p class="eyebrow"><span class="eyebrow-line"></span>馆藏珍品</p>
            <h1 id="exhibit-title">正在读取展签</h1>
            <p id="exhibit-accession" class="accession"></p>
          </div>

          <div class="rule" aria-hidden="true"><span></span></div>

          <div class="description-block">
            <p class="section-label">展签说明</p>
            <p id="exhibit-description" class="description"></p>
          </div>

          <div class="era-block">
            <p class="section-label">时代标签</p>
            <ul id="era-tags" class="era-tags" aria-label="时代标签"></ul>
            <p id="era-empty" class="era-empty" hidden>暂无时代标签</p>
          </div>

          <figure class="line-card">
            <figcaption><span>线图</span><small>形制与纹样示意</small></figcaption>
            <div id="line-stage" class="line-stage is-loading">
              <img id="line-image" alt="" draggable="false" decoding="async" />
              <div id="line-fallback" class="line-fallback" hidden>
                <span aria-hidden="true">⌁</span>
                <b>线图暂不可用</b>
              </div>
            </div>
          </figure>
        </article>
      </section>

      <footer class="footer">
        <p>左右滑动或使用方向键切换展项 · 双击文物图像查看纹饰</p>
        <p class="autoplay-status"><span aria-hidden="true"></span>闭馆轮播已就绪</p>
      </footer>
    </div>

    <div id="zoom-layer" class="zoom-layer" hidden role="dialog" aria-modal="true" aria-label="文物纹饰放大查看">
      <button id="zoom-close" class="zoom-close" type="button" aria-label="关闭放大视图">×</button>
      <div id="zoom-viewport" class="zoom-viewport">
        <img id="zoom-image" alt="" draggable="false" />
      </div>
      <div class="zoom-caption"><span>纹饰细部</span><small>拖动平移 · 滚轮缩放 · Esc 关闭</small></div>
    </div>
    <div id="live-region" class="sr-only" aria-live="polite"></div>
  `;

  const get = <T extends Element>(selector: string): T => {
    const node = root.querySelector<T>(selector);
    if (!node) throw new Error(`Missing required element: ${selector}`);
    return node;
  };

  return {
    app: root,
    exhibit: get("#exhibit"),
    heroStage: get("#hero-stage"),
    heroImage: get("#hero-image"),
    heroFallback: get("#hero-fallback"),
    lineStage: get("#line-stage"),
    lineImage: get("#line-image"),
    lineFallback: get("#line-fallback"),
    title: get("#exhibit-title"),
    accession: get("#exhibit-accession"),
    description: get("#exhibit-description"),
    eraTags: get("#era-tags"),
    eraEmpty: get("#era-empty"),
    counterCurrent: get("#counter-current"),
    counterTotal: get("#counter-total"),
    progress: get("#progress"),
    previous: get("#previous"),
    next: get("#next"),
    zoomLayer: get("#zoom-layer"),
    zoomViewport: get("#zoom-viewport"),
    zoomImage: get("#zoom-image"),
    zoomClose: get("#zoom-close"),
    liveRegion: get("#live-region")
  };
}
