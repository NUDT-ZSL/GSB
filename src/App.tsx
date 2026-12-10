import { useSyncExternalStore } from 'react';
import LegendPage from './components/LegendPage';
import ProfilePage from './components/ProfilePage';
import { workbench } from './store';
import type { RouteId } from './types';

function navigateHandler(route: RouteId) {
  return (event: React.MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    workbench.navigate(route);
  };
}

export default function App() {
  const state = useSyncExternalStore(workbench.subscribe, workbench.getSnapshot);

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">GSB</span>
          <div>
            <h1>区域地质调查所 · 剖面浏览工作台</h1>
            <p>本地静态产物 · 岩性图层 / 多比例尺 / 双版图例一致性</p>
          </div>
        </div>
        <nav className="main-nav" aria-label="主导航">
          <a
            href="/profile"
            data-testid="nav-profile"
            className={state.route === 'profile' ? 'nav-link is-active' : 'nav-link'}
            aria-current={state.route === 'profile' ? 'page' : undefined}
            onClick={navigateHandler('profile')}
          >
            剖面浏览
          </a>
          <a
            href="/legend"
            data-testid="nav-legend"
            className={state.route === 'legend' ? 'nav-link is-active' : 'nav-link'}
            aria-current={state.route === 'legend' ? 'page' : undefined}
            onClick={navigateHandler('legend')}
          >
            图例说明
          </a>
        </nav>
        <div className="header-status" aria-live="polite">
          <span className={`ready-dot ${state.ready ? 'is-ready' : 'is-loading'}`} data-testid="header-ready-dot" />
          <span data-testid="header-legend-version" data-legend-content-id={state.legend?.manifest.contentId ?? ''}>
            {state.legend ? state.legend.manifest.version : '图例同步中'}
          </span>
        </div>
      </header>

      <main className="app-main">
        <div
          className={`route-panel ${state.route === 'profile' ? 'route-panel--active' : ''}`}
          aria-hidden={state.route !== 'profile'}
        >
          <ProfilePage />
        </div>
        <div
          className={`route-panel ${state.route === 'legend' ? 'route-panel--active' : ''}`}
          aria-hidden={state.route !== 'legend'}
        >
          <LegendPage />
        </div>
      </main>

      <footer className="app-footer">
        <span>GSB Field Profile Workbench · 构建产物本地托管</span>
        <span>状态、档位与图例开关由会话状态保持；图例按内容哈希原子切换</span>
      </footer>
    </div>
  );
}
