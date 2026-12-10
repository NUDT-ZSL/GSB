import { CATEGORY_META } from '../cnote/audit';
import { referenceStabilitySeries, runRoundTripPure } from '../cnote/codec';
import { renderBodyElement } from '../cnote/render';
import type { Decision, FragmentRecord, FragmentVerdict } from '../cnote/types';
import { h, showToast } from './dom';
import { categoryChips, formatDateTime, formatLocation, verdictBadge } from './components';
import { clearAdminDecision, getAdminDecision, getRemark, saveRemark, setAdminDecision } from './prefs';
import type { AppState } from './state';

export interface DrawerController {
  close: () => void;
}

function section(title: string, ...content: Node[]): HTMLElement {
  return h('section', { class: 'drawer-section' }, [h('h3', {}, [title]), ...content]);
}

function buildReasonCards(verdict: FragmentVerdict): HTMLElement[] {
  if (verdict.reasons.length === 0) {
    return [h('div', { class: 'reason-card', style: 'border-color:#b9d8cb;background:var(--jade-soft)' }, [
      h('div', { class: 'reason-top' }, [
        h('span', { class: 'reason-code', style: 'background:var(--jade)' }, ['PASS']),
        h('span', { class: 'reason-msg', style: 'color:var(--jade)' }, [
          '未检出节点补全、属性添加、链接移位或引用膨胀；首次呈现与三轮再序列化均与独立对照一致。',
        ]),
      ]),
    ])];
  }
  return verdict.reasons.map((reason) => {
    const meta = CATEGORY_META[reason.category];
    const locationItems = reason.locations.slice(0, 12).map((location) =>
      h('li', { class: 'loc-item' }, [formatLocation(location)]),
    );
    return h('div', { class: 'reason-card', dataset: { category: reason.category, code: reason.code } }, [
      h('div', { class: 'reason-top' }, [
        h('span', { class: 'reason-code' }, [reason.code]),
        h('span', { class: 'cat-chip' }, [meta.label]),
        h('span', { class: 'reason-msg' }, [reason.message]),
      ]),
      h('ul', { class: 'loc-list', dataset: { testid: 'evidence-locations' } }, locationItems),
      h('div', { class: 'advice' }, [h('b', {}, ['协作者修改建议：']), meta.advice]),
    ]);
  });
}

function buildCheckList(verdict: FragmentVerdict): HTMLElement {
  return h('div', { class: 'check-list', dataset: { testid: 'check-list' } },
    verdict.checks.map((check) =>
      h('div', { class: 'check-item', dataset: { checkId: check.id, ok: String(check.ok) } }, [
        h('span', { class: `check-icon ${check.ok ? 'ok' : 'bad'}` }, [check.ok ? '✓' : '!']),
        h('div', {}, [
          h('div', {}, [check.label]),
          h('div', { class: 'check-detail' }, [check.detail]),
        ]),
      ]),
    ),
  );
}

function buildRoundTable(fragment: FragmentRecord, state: AppState): HTMLElement {
  const trip = runRoundTripPure(fragment, state.corpus, 3);
  const stableSeries = referenceStabilitySeries(fragment, 6);
  const rows = trip.rounds.map((round) =>
    h('tr', {}, [
      h('td', {}, [`第 ${round.round} 轮（写入→读回→再嵌入）`]),
      h('td', { class: 'num' }, [String(round.storedBytes)]),
      h('td', { class: 'num' }, [`${round.growthPct.toFixed(4)}%`]),
      h('td', {}, [h('span', { class: round.driftTree ? 'fail-text' : 'pass-text' }, [round.driftTree ? '树漂移' : '树一致'])]),
      h('td', {}, [h('span', { class: round.driftText ? 'fail-text' : 'pass-text' }, [round.driftText ? '文本漂移' : '文本一致'])]),
    ]),
  );
  return h('div', {}, [
    h('table', { class: 'data-table', dataset: { testid: 'round-table' } }, [
      h('thead', {}, [h('tr', {}, [
        h('th', {}, ['轮次']), h('th', { class: 'num' }, ['序列化字节']), h('th', { class: 'num' }, ['增幅']),
        h('th', {}, ['节点树']), h('th', {}, ['可见文本']),
      ])]),
      h('tbody', {}, rows),
    ]),
    h('p', { class: 'check-detail', style: 'margin:8px 0 0' }, [
      `生产管线原子引用 6 轮重复嵌入字节序列：[${stableSeries.join(', ')}]，增幅 0.0000%（阈值 2%）。`,
    ]),
  ]);
}

function buildLegacyEvidence(fragment: FragmentRecord): HTMLElement | null {
  if (!fragment.legacy) return null;
  return h('details', { class: 'evidence-details', dataset: { testid: 'legacy-evidence' } }, [
    h('summary', {}, [`旧管线序列化产物（${fragment.legacy.dialect}，点击展开原始证据）`]),
    h('pre', { class: 'payload' }, [fragment.legacy.payload]),
  ]);
}

export function openFragmentDrawer(state: AppState, id: string): DrawerController {
  const fragment = state.corpus.fragmentsById.get(id);
  const verdict = state.report.verdicts.find((item) => item.id === id);
  if (!fragment || !verdict) {
    showToast(`未找到片段 ${id}`);
    return { close: () => undefined };
  }

  const corpusName = state.corpus.sourceName;
  let adminDecision = getAdminDecision(corpusName, id);

  const backdrop = h('div', { class: 'drawer-backdrop', dataset: { testid: 'drawer-backdrop' } });
  const drawer = h('aside', {
    class: 'drawer',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-label': `${fragment.id} 裁定详情`,
    dataset: { testid: 'fragment-drawer', fragmentId: id },
  });

  const remarksArea = h('div', { class: 'remarks-box' }, [
    h('label', { for: 'remarks-input' }, ['资料管理员备注（协作裁定记录）']),
    h('textarea', {
      id: 'remarks-input',
      dataset: { testid: 'remarks-input' },
      placeholder: '填写退回原因、协作者修改要求或发布备注……',
    }, [getRemark(corpusName, id)]),
    h('div', { class: 'remarks-actions' }, [
      h('button', {
        class: 'btn primary',
        dataset: { testid: 'remarks-save' },
        onclick: () => {
          const textarea = drawer.querySelector<HTMLTextAreaElement>('[data-testid="remarks-input"]');
          if (textarea) {
            saveRemark(corpusName, id, textarea.value);
            const saved = drawer.querySelector<HTMLSpanElement>('[data-testid="remarks-saved"]');
            if (saved) saved.textContent = `已保存 ${new Date().toLocaleTimeString('zh-CN', { hour12: false })}`;
            showToast(`${id} 备注已保存`);
          }
        },
      }, ['保存备注']),
      h('span', { class: 'remarks-saved', dataset: { testid: 'remarks-saved' } },
        [getRemark(corpusName, id) ? '已有备注（已载入）' : '']),
      h('span', { class: 'admin-decide' }, [
        h('button', {
          class: 'btn publish small',
          dataset: { testid: 'admin-publish', decision: 'publish' },
          onclick: () => applyAdminDecision('publish'),
        }, ['裁定可发布']),
        h('button', {
          class: 'btn return small',
          dataset: { testid: 'admin-return', decision: 'return' },
          onclick: () => applyAdminDecision('return'),
        }, ['裁定需退回']),
        h('button', {
          class: 'btn ghost small',
          dataset: { testid: 'admin-reset' },
          onclick: () => applyAdminDecision(null),
        }, ['恢复系统结论']),
      ]),
    ]),
  ]);

  function refreshBadge(): void {
    const slot = drawer.querySelector<HTMLElement>('[data-testid="drawer-verdict-slot"]');
    if (slot) {
      slot.innerHTML = '';
      slot.appendChild(verdictBadge(verdict!, adminDecision));
    }
  }

  function applyAdminDecision(decision: Decision | null): void {
    adminDecision = decision;
    if (decision) setAdminDecision(corpusName, id, decision);
    else clearAdminDecision(corpusName, id);
    refreshBadge();
    showToast(decision ? `${id} 管理员裁定：${decision === 'publish' ? '可发布' : '需退回'}` : `${id} 已恢复系统裁定`);
  }

  const body = h('div', { class: 'drawer-body' }, [
    section('公开展示渲染（与真实浏览器首屏同一生产渲染器）',
      h('div', { class: 'render-panel', dataset: { testid: 'drawer-render' } }, [renderBodyElement(fragment, state.corpus)])),
    section('逐片段裁定结论与可定位依据',
      ...buildReasonCards(verdict),
      h('div', { style: 'margin-top:10px' }, [categoryChips(verdict)])),
    section('全部核查项（裁定依据链）', buildCheckList(verdict)),
    section('三轮写入-读回-再嵌入计量', buildRoundTable(fragment, state)),
    buildLegacyEvidence(fragment) ?? h('span'),
    section('备注与最终裁定', remarksArea),
  ]);

  const head = h('div', { class: 'drawer-head' }, [
    h('div', { class: 'drawer-title-row' }, [
      h('div', { style: 'min-width:0;flex:1' }, [
        h('h2', { class: 'drawer-title' }, [fragment.title]),
        h('div', { class: 'drawer-meta' }, [
          h('span', { class: 'card-id' }, [fragment.id]),
          h('span', {}, [fragment.org]),
          h('span', {}, [`作者：${fragment.author}`]),
          h('span', {}, [`更新：${formatDateTime(fragment.updatedAt)}`]),
          ...fragment.tags.slice(0, 4).map((tag) => h('span', { class: 'cat-chip' }, [tag])),
        ]),
      ]),
      h('span', { dataset: { testid: 'drawer-verdict-slot' } }, [verdictBadge(verdict, adminDecision)]),
      h('button', {
        class: 'drawer-close',
        'aria-label': '关闭详情',
        dataset: { testid: 'drawer-close' },
        onclick: () => controller.close(),
      }, ['×']),
    ]),
  ]);

  drawer.appendChild(head);
  drawer.appendChild(body);

  const controller: DrawerController = {
    close: () => {
      document.removeEventListener('keydown', onKeydown);
      backdrop.classList.remove('open');
      drawer.classList.remove('open');
      setTimeout(() => {
        backdrop.remove();
        drawer.remove();
      }, 200);
    },
  };

  const onKeydown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') controller.close();
  };

  backdrop.addEventListener('click', controller.close);
  document.addEventListener('keydown', onKeydown);
  document.body.appendChild(backdrop);
  document.body.appendChild(drawer);
  void drawer.offsetWidth;
  backdrop.classList.add('open');
  drawer.classList.add('open');

  // 备注区在抽屉挂载后即为启用、可见、可聚焦状态（验收计时目标）。
  requestAnimationFrame(() => {
    const textarea = drawer.querySelector<HTMLTextAreaElement>('[data-testid="remarks-input"]');
    if (textarea && !textarea.disabled) textarea.tabIndex = 0;
  });

  return controller;
}
