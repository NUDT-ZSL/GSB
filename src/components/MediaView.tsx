import { useEffect, useRef, useState } from 'react';
import type { CorpusProfile, ReadyRecord } from '../types';
import { auditBridge, EXPECTED_BLOCK_IDS } from '../lib/audit-bridge';
import { collectBlockChecks, hasReadableBlocks, readCanvasCheck, sampleCanvasPixels } from '../lib/content-check';
import { MediaStageController } from '../lib/media-stage-controller';
import ChartPanel from './ChartPanel';

interface MediaViewProps {
  profile: 'standard' | 'scale';
  corpus: CorpusProfile;
  initialExhibitId: string;
  onExit: () => void;
}

export default function MediaView({ profile, corpus, initialExhibitId, onExit }: MediaViewProps) {
  const [selectedId, setSelectedId] = useState(initialExhibitId);
  const [ready, setReady] = useState(false);
  const [canvasCss, setCanvasCss] = useState('测量中');
  const rootRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const selected = corpus.exhibits.find((exhibit) => exhibit.id === selectedId) ?? corpus.exhibits[0];

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;

    const controller = new MediaStageController(canvas, selected);
    auditBridge.registerController(controller);
    setReady(false);
    setCanvasCss('测量中');
    let cancelled = false;

    controller.start().then(async () => {
      if (cancelled) return;
      await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
      await document.fonts.ready.catch(() => undefined);

      for (let attempt = 0; attempt < 60; attempt += 1) {
        if (cancelled) return;
        const blocks = collectBlockChecks(rootRef.current ?? document);
        const canvasCheck = readCanvasCheck(canvas);
        const pixel = sampleCanvasPixels(canvas);
        setCanvasCss(`${canvasCheck.cssWidth}×${canvasCheck.cssHeight}`);
        if (
          hasReadableBlocks(blocks, EXPECTED_BLOCK_IDS) &&
          pixel.brightnessVariance > 3 &&
          pixel.nonConstantRatio > 0.15
        ) {
          const readyAt = performance.now();
          const record: ReadyRecord = {
            round: auditBridge.round,
            startedAt: auditBridge.switchStartedAt,
            readyAt,
            latencyMs: readyAt - auditBridge.switchStartedAt,
            blocks,
            canvas: canvasCheck,
            pixel,
            residency: auditBridge.snapshotResidency(),
          };
          auditBridge.reportReady(record);
          setReady(true);
          return;
        }
        await new Promise<void>((resolve) => setTimeout(resolve, 25));
      }
      console.error('media readiness timeout', { round: auditBridge.round, selectedId: selected.id });
    }).catch((error: unknown) => {
      console.error('media controller failed', error);
    });

    return () => {
      cancelled = true;
      controller.dispose();
      auditBridge.unregisterController(controller);
      auditBridge.markDisposed(auditBridge.round);
    };
  }, [selected]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onExit();
    };
    window.addEventListener('keydown', handleKeyDown);
    auditBridge.trackListener('window:escape');
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      auditBridge.untrackListener('window:escape');
    };
  }, [onExit]);

  const viewportText = `${window.innerWidth}×${window.innerHeight} @${window.devicePixelRatio}x`;

  return (
    <div className="media-page media-overlay" ref={rootRef} data-profile={profile}>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">城</span>
          <div>
            <strong>城市记忆数字展陈</strong>
            <small>MEDIA RESIDENCY READINESS CONSOLE</small>
          </div>
        </div>
        <div className="badges">
          <span className="badge">{corpus.batchId}</span>
          <span className="badge" data-testid="viewport-badge">{viewportText}</span>
        </div>
      </header>

      <div className="media-shell">
        <div className="media-heading">
          <button type="button" className="back-button" data-testid="exit-media" onClick={onExit}>
            ← 返回展厅总览
          </button>
          <div className="heading-text">
            <p className="eyebrow">城市记忆数字展陈 · {profile === 'standard' ? '标准批' : '三倍扩展批'}</p>
            <h1>多分辨率展陈媒体区</h1>
          </div>
          <div
            className="session-meta badge session-badge"
            data-content-block="session-meta"
            data-testid="session-meta"
          >
            {corpus.batchId} · 轮次 {auditBridge.round || '冷启动'} · {viewportText}
          </div>
        </div>

        <main className="media-grid">
          <section className="stage-column">
            <article className="stage-card" data-content-block="clip-player" data-testid="clip-player">
              <div className="canvas-wrap">
                <canvas
                  ref={canvasRef}
                  width={1280}
                  height={720}
                  data-testid="media-canvas"
                  aria-label={`${selected.title}多分辨率展陈画布`}
                />
                <div className="live-pill"><span className="live-dot" />LIVE</div>
                <div className="canvas-overlay-title">
                  <h2>{selected.title}</h2>
                  <p>城市记忆数字展陈 · {selected.theme}</p>
                </div>
              </div>
              <div className={`canvas-status ${ready ? 'is-ready' : 'is-pending'}`} data-content-block="canvas-status" data-testid="canvas-status">
                <span className={`status-dot ${ready ? 'ok' : 'pending'}`} />
                {ready
                  ? `可读：7/7 内容块；画布后备 1280×720，CSS ${canvasCss}`
                  : '正在解码当前分辨率媒体并核对可读内容…'}
              </div>
            </article>

            <article className="caption-card" data-content-block="media-caption" data-testid="media-caption">
              <h2>{selected.title}</h2>
              <p>{selected.summary}</p>
              <div className="meta-chips">
                <div><span>主题</span><strong>{selected.theme}</strong></div>
                <div><span>可选分辨率</span><strong>480w / 960w / 1440w</strong></div>
                <div><span>加载策略</span><strong>仅载入当前画布所需一档，不预取全部条目</strong></div>
              </div>
            </article>

            <article className="animation-card" data-content-block="animation-info" data-testid="animation-info">
              <h2>动效区状态</h2>
              <p>
                RAF 动画层 {selected.animationLayers} 层、粒子密度 {selected.animationDensity}×、目标 60fps；
                离开媒体视图时取消 RAF、清空 Image 引用并注销控制器。
              </p>
              <div className="animation-metrics">
                <span>解码状态：{ready ? '已完成且首帧已绘制' : '等待解码'}</span>
                <span>视图策略：进入即建控制器，退出彻底释放</span>
                <span>未整体禁用动效</span>
              </div>
            </article>
          </section>

          <aside className="info-column">
            <ChartPanel exhibit={selected} />

            <section className="library-card" data-content-block="media-library" data-testid="media-library">
              <div className="card-head">
                <div>
                  <h2>展陈条目</h2>
                  <p>共 {corpus.mediaCount} 条；切换条目才加载对应分辨率素材。</p>
                </div>
                <span className="unit-pill">{corpus.fingerprint.slice(0, 10)}</span>
              </div>
              <ol className="library-list" data-testid="media-library-list">
                {corpus.exhibits.map((exhibit) => (
                  <li key={exhibit.id}>
                    <button
                      type="button"
                      className={`library-item ${exhibit.id === selected.id ? 'active' : ''}`}
                      onClick={() => setSelectedId(exhibit.id)}
                    >
                      <span className="item-no">{String(exhibit.ordinal).padStart(2, '0')}</span>
                      <span className="item-text">
                        <strong>{exhibit.title}</strong>
                        <small>{exhibit.theme}</small>
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
            </section>
          </aside>
        </main>
      </div>
    </div>
  );
}
