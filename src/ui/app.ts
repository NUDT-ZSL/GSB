import { h } from './dom';
import { mountAboutView } from './about-view';
import { mountLabView } from './lab-view';
import { mountPublicView } from './public-view';
import { mountReviewView } from './review-view';
import type { AppState } from './state';

const NAV_ITEMS: Array<[string, string]> = [
  ['#/public', '公开展示'],
  ['#/review', '裁定工作台'],
  ['#/lab', '保真实验室'],
  ['#/about', '交付对应'],
];

function closeAnyDrawer(): void {
  document.querySelector('[data-testid="drawer-backdrop"]')?.remove();
  document.querySelector('[data-testid="fragment-drawer"]')?.remove();
}

export function mountApp(state: AppState): void {
  const root = document.getElementById('app');
  if (!root) throw new Error('缺少 #app 挂载点');
  // 移除 main.ts 在启动期插入的加载指示，避免其留在 sticky 顶栏之前。
  root.replaceChildren();
  const meta = __BUILD_META__;

  const nav = h('nav', { class: 'nav', 'aria-label': '主导航' },
    NAV_ITEMS.map(([href, label]) => h('a', { href, dataset: { route: href } }, [label])),
  );

  const topbar = h('header', { class: 'topbar' }, [
    h('a', { class: 'brand', href: '#/public', 'aria-label': '文物协作注释平台首页' }, [
      h('span', { class: 'brand-seal', 'aria-hidden': 'true' }, ['文']),
      h('span', { class: 'brand-text' }, [
        h('div', { class: 'brand-title' }, ['文物协作注释 · 发布裁定台']),
        h('div', { class: 'brand-sub' }, ['CNOTE FIDELITY · PER-FRAGMENT ADJUDICATION']),
      ]),
    ]),
    nav,
    h('a', {
      class: 'build-badge',
      href: '#/about',
      title: '查看构建与语料对应关系',
      dataset: { testid: 'build-badge' },
    }, [`${meta.buildId} · ${state.corpus.sourceName}`]),
  ]);

  const view = h('main', { class: 'page', id: 'view', dataset: { testid: 'app-view' } });
  root.appendChild(topbar);
  root.appendChild(view);

  let cleanup: (() => void) | undefined;
  const route = (): void => {
    closeAnyDrawer();
    cleanup?.();
    cleanup = undefined;
    view.innerHTML = '';
    const hash = window.location.hash || '#/public';
    for (const link of Array.from(nav.querySelectorAll('a'))) {
      const routeHref = link.dataset.route ?? '';
      const active = routeHref === hash || (routeHref === '#/review' && hash.startsWith('#/review/'));
      link.classList.toggle('active', active);
    }
    if (hash.startsWith('#/review')) {
      const initialId = hash.split('/')[2];
      cleanup = mountReviewView(view, state, initialId);
    } else if (hash === '#/lab') {
      cleanup = mountLabView(view, state);
    } else if (hash === '#/about') {
      cleanup = mountAboutView(view, state);
    } else {
      cleanup = mountPublicView(view, state);
    }
  };

  window.addEventListener('hashchange', route);
  route();
}
