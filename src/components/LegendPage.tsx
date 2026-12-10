import { useSyncExternalStore } from 'react';
import { workbench } from '../store';

export default function LegendPage() {
  const state = useSyncExternalStore(workbench.subscribe, workbench.getSnapshot);
  const bundle = state.legend;
  const profile = state.profile;

  return (
    <div className="legend-page" data-testid="legend-page">
      <div className="legend-page-toolbar card">
        <div>
          <h1>图例说明页</h1>
          <p>查阅当前托管版本的图例图片、符号编码与剖面岩性映射；返回后恢复原剖面档位和开关。</p>
        </div>
        <a
          className="button button--primary back-profile-link"
          href="/profile"
          data-testid="back-to-profile"
          onClick={(event) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
            event.preventDefault();
            workbench.navigate('profile');
          }}
        >
          返回剖面页
        </a>
      </div>

      {!bundle ? (
        <section className="card legend-page-loading" data-testid="legend-page-loading" aria-busy="true">
          <div className="loading-spinner" aria-hidden="true" />
          <h2>正在同步当前版图例</h2>
          <p>资源映射与全部符号校验完成前，页面不会显示可能错配的旧符号。</p>
        </section>
      ) : (
        <>
          <section className="card legend-version-banner" data-testid="legend-page-version" data-legend-content-id={bundle.manifest.contentId}>
            <div>
              <h2>{bundle.manifest.title}</h2>
              <p>
                版本号 <strong data-testid="legend-page-version-value">{bundle.manifest.version}</strong>
                {' '}· 内容标识 <code>{bundle.manifest.contentId}</code>
              </p>
              {bundle.manifest.replacementNote && <p className="replacement-note">{bundle.manifest.replacementNote}</p>}
            </div>
            <div className="consistency-badge" data-testid="legend-consistency-badge">
              逐层一致
              <strong>{profile?.layers.length ?? 0} 层 / {bundle.manifest.entries.length} 条目</strong>
            </div>
          </section>

          <section className="card legend-sheet-card">
            <div className="panel-heading">
              <h2>图例图片</h2>
              <span className="hint">同一文件名 `legend-sheet.svg`，按当前内容哈希加载</span>
            </div>
            <div className="legend-sheet-wrap">
              <img
                className="legend-sheet-image"
                data-testid="legend-sheet-image"
                data-legend-content-id={bundle.manifest.contentId}
                data-content-hash={bundle.sheetAsset.hash}
                src={bundle.sheetAsset.blobUrl}
                alt={`${bundle.manifest.version} 图例图版`}
              />
            </div>
          </section>

          <section className="card mapping-table-card">
            <div className="panel-heading">
              <h2>符号条目与剖面映射</h2>
              <button type="button" className="button button--small" data-testid="legend-page-resync" onClick={() => void workbench.loadLegend('reload')}>
                重新读取同名资源
              </button>
            </div>
            <div className="table-scroll">
              <table className="mapping-table" data-testid="legend-mapping-table">
                <thead>
                  <tr>
                    <th>符号</th>
                    <th>编码</th>
                    <th>图例条目</th>
                    <th>资源文件</th>
                    <th>内容哈希</th>
                    <th>剖面图层</th>
                  </tr>
                </thead>
                <tbody>
                  {bundle.manifest.entries.map((entry) => {
                    const asset = bundle.assets.get(entry.symbolPath);
                    const mappedLayers = profile?.layers
                      .filter((layer) => (bundle.manifest.mappings[layer.lithologyKey] ?? layer.lithologyKey) === entry.key)
                      .map((layer) => layer.id) ?? [];
                    return (
                      <tr key={entry.key} data-mapping-row={entry.key} data-unit-code={entry.code}>
                        <td>
                          <img
                            className="table-symbol"
                            data-legend-page-symbol
                            data-legend-content-id={bundle.manifest.contentId}
                            data-content-hash={asset?.hash ?? ''}
                            src={asset?.blobUrl}
                            width="46"
                            height="46"
                            alt=""
                          />
                        </td>
                        <td><strong>{entry.code}</strong></td>
                        <td>{entry.name}</td>
                        <td><code>{entry.symbolPath}</code></td>
                        <td><code className="hash-cell">{asset?.hash.slice(0, 16) ?? '—'}</code></td>
                        <td data-mapped-layers={mappedLayers.join(',')}>
                          {mappedLayers.length > 0 ? mappedLayers.join('、') : '当前资料未使用'}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
