import type { CorpusProfile } from '../types';
import ChartPanel from './ChartPanel';

interface OverviewProps {
  profile: 'standard' | 'scale';
  corpus: CorpusProfile;
  onEnter: (exhibitId?: string) => void;
  hidden?: boolean;
}

export default function Overview({ profile, corpus, onEnter, hidden = false }: OverviewProps) {
  return (
    <div className={`overview-page${hidden ? ' is-hidden' : ''}`} aria-hidden={hidden}>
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
          <span className="badge">1920×1080 / 1024×768</span>
        </div>
      </header>
      <main className="overview-main">
        <section className="hero-card">
          <p className="eyebrow">城市记忆数字展陈 · {profile === 'standard' ? '标准批 12 条' : '三倍扩展批 36 条'}</p>
          <h1>多分辨率展陈媒体<br />长会话驻留与切换验收</h1>
          <p className="hero-copy">
            页面由多分辨率媒体、RAF 动效区与图表化信息区组成。进入媒体视图时只载入当前画布所需档位，
            退出时取消动画、释放图像与控制器；不整体前置媒体，也不关闭动效。
          </p>
          <button type="button" className="primary-button" data-testid="enter-media" onClick={() => onEnter()}>
            进入媒体视图 <span aria-hidden="true">→</span>
          </button>
          <div className="overview-facts">
            <div><strong>{corpus.mediaCount}</strong><span>展陈条目</span></div>
            <div><strong>480/960/1440</strong><span>三档分辨率</span></div>
            <div><strong>40 轮</strong><span>进出与双视口交替</span></div>
            <div><strong>1 Mbps</strong><span>长会话弱网档位</span></div>
          </div>
        </section>
        <section className="overview-bottom">
          <ChartPanel exhibit={corpus.exhibits[0]} block={false} />
          <section className="library-card overview-library">
            <div className="card-head">
              <div>
                <h2>本批展陈条目</h2>
                <p>选择条目会进入媒体视图并只请求该条目的当前分辨率素材。</p>
              </div>
              <span className="unit-pill">{corpus.fingerprint.slice(0, 12)}</span>
            </div>
            <ol className="library-list compact">
              {corpus.exhibits.map((exhibit) => (
                <li key={exhibit.id}>
                  <button type="button" className="library-item" data-testid={`overview-entry-${exhibit.ordinal}`} onClick={() => onEnter(exhibit.id)}>
                    <span className="item-no">{String(exhibit.ordinal).padStart(2, '0')}</span>
                    <span className="item-text">
                      <strong>{exhibit.title}</strong>
                      <small>{exhibit.theme} · {exhibit.resolutions.length} 档</small>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </section>
        </section>
      </main>
    </div>
  );
}
