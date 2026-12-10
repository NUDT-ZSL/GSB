import { useLayoutEffect, useSyncExternalStore } from 'react';
import { captureGeometry, layoutMarks, pointsToPath, PROFILE_TITLES, zoomTransform } from '../geometry';
import { workbench } from '../store';
import type { LegendEntry, LegendAsset, ProfileDocument } from '../types';

function resolveEntry(profile: ProfileDocument | null, entryKey: string | undefined): LegendEntry | null {
  const bundle = workbench.getSnapshot().legend;
  if (!bundle || !entryKey) return null;
  const mappedKey = bundle.manifest.mappings[entryKey] ?? entryKey;
  return bundle.manifest.entries.find((entry) => entry.key === mappedKey) ?? null;
}

function resolveAsset(entry: LegendEntry | null): LegendAsset | null {
  const bundle = workbench.getSnapshot().legend;
  if (!bundle || !entry) return null;
  return bundle.assets.get(entry.symbolPath) ?? null;
}

function ProfileMap() {
  const state = useSyncExternalStore(workbench.subscribe, workbench.getSnapshot);
  const profile = state.profile;
  const scaleLevel = profile?.scaleLevels[state.scaleIndex] ?? profile?.scaleLevels[0];
  const zoomTransformValue = profile ? zoomTransform(profile, state.scaleIndex) : '';
  const laidMarks = profile ? layoutMarks(profile.marks) : [];

  useLayoutEffect(() => {
    workbench.recordZoomFrame('layout');
    const firstFrame = requestAnimationFrame(() => {
      const secondFrame = requestAnimationFrame(() => workbench.recordZoomFrame('paint'));
      return () => cancelAnimationFrame(secondFrame);
    });
    return () => cancelAnimationFrame(firstFrame);
  }, [state.zoomRevision, state.scaleIndex]);

  useLayoutEffect(() => {
    workbench.notifyProfileDomRendered();
  });

  if (!profile) {
    return (
      <div className="map-loading" data-testid="profile-map-loading" role="status">
        <div className="loading-spinner" aria-hidden="true" />
        <p>正在读取剖面资料…</p>
      </div>
    );
  }

  const bundle = state.legend;
  const plotClip = 'gsb-plot-clip';

  return (
    <svg
      id="profile-svg"
      className="profile-svg"
      data-testid="profile-map"
      data-profile-document={profile.id}
      data-scale-index={state.scaleIndex}
      data-zoom-revision={state.zoomRevision}
      data-legend-ready={state.legendStatus === 'ready' ? 'true' : 'false'}
      viewBox={`0 0 ${profile.extent.width} ${profile.extent.height}`}
      role="img"
      aria-label={`${profile.title}，当前比例尺 ${scaleLevel?.label ?? ''}，岩性层 ${profile.layers.length} 个`}
    >
      <defs>
        <clipPath id={plotClip}>
          <rect x="36" y="36" width="1128" height="612" rx="12" />
        </clipPath>
      </defs>

      <rect x="0" y="0" width={profile.extent.width} height={profile.extent.height} fill="#eef4f3" />
      <rect x="36" y="36" width="1128" height="612" rx="12" fill="#fbfcf7" stroke="#91a5ac" strokeWidth="2" />

      <g className="grid-layer" aria-hidden="true">
        {Array.from({ length: 11 }, (_, index) => 100 + index * 100).map((x) => (
          <line key={`grid-x-${x}`} x1={x} y1="48" x2={x} y2="620" stroke="#e2eaec" strokeWidth="1" />
        ))}
        {Array.from({ length: 6 }, (_, index) => 100 + index * 100).map((y) => (
          <line key={`grid-y-${y}`} x1="48" y1={y} x2="1152" y2={y} stroke="#e2eaec" strokeWidth="1" />
        ))}
        {Array.from({ length: 6 }, (_, index) => 100 + index * 100).map((y) => (
          <text key={`axis-y-${y}`} x="30" y={y + 4} textAnchor="end" className="axis-text">
            {y}
          </text>
        ))}
        {Array.from({ length: 6 }, (_, index) => 100 + index * 200).map((x) => (
          <text key={`axis-x-${x}`} x={x} y="672" textAnchor="middle" className="axis-text">
            {x - 100} m
          </text>
        ))}
      </g>

      <g clipPath={`url(#${plotClip})`}>
        <g data-zoom-group transform={zoomTransformValue}>
          <g data-lithology-layers>
            {profile.layers.map((layer) => {
              const entry = resolveEntry(profile, layer.lithologyKey);
              const fill = entry?.color ?? '#dce5e8';
              return (
                <path
                  key={layer.id}
                  data-geometry-id={`geo-layer-${layer.id}`}
                  data-layer-path={layer.id}
                  data-layer-id={layer.id}
                  data-lithology-key={layer.lithologyKey}
                  data-mapped-entry-key={entry?.key ?? ''}
                  data-unit-code={entry?.code ?? ''}
                  d={pointsToPath(layer.polygon, true)}
                  fill={fill}
                  fillOpacity={entry ? 0.78 : 0.9}
                  stroke="#20343d"
                  strokeWidth="1.6"
                  strokeLinejoin="round"
                >
                  <title>{`${layer.id} ${layer.name} → ${entry ? `${entry.code} ${entry.name}` : '图例同步中'}`}</title>
                </path>
              );
            })}
          </g>

          <g data-boundaries>
            {profile.boundaries.map((boundary) => (
              <path
                key={boundary.id}
                data-geometry-id={`geo-boundary-${boundary.id}`}
                data-boundary-id={boundary.id}
                data-boundary-kind={boundary.kind}
                d={pointsToPath(boundary.points)}
                fill="none"
                stroke={boundary.kind === 'ground-surface' ? '#0b2530' : '#17323d'}
                strokeWidth={boundary.kind === 'ground-surface' ? 3.2 : 2.1}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ))}
          </g>

          {profile.stationLine && (
            <g data-station-line>
              <path
                data-geometry-id="geo-station-line"
                d={pointsToPath(profile.stationLine.points)}
                fill="none"
                stroke="#b7410e"
                strokeWidth="4"
                strokeLinecap="round"
              />
              {profile.stationLine.points[0] && profile.stationLine.points[profile.stationLine.points.length - 1] && (
                <>
                  <circle cx={profile.stationLine.points[0][0]} cy={profile.stationLine.points[0][1]} r="6" fill="#b7410e" stroke="#fff" strokeWidth="2" />
                  <circle
                    cx={profile.stationLine.points[profile.stationLine.points.length - 1][0]}
                    cy={profile.stationLine.points[profile.stationLine.points.length - 1][1]}
                    r="6"
                    fill="#b7410e"
                    stroke="#fff"
                    strokeWidth="2"
                  />
                  <text x="92" y="608" textAnchor="start" className="station-label" data-geometry-id="geo-station-label">
                    {profile.stationLine.label}
                  </text>
                </>
              )}
            </g>
          )}

          <g data-lithology-labels>
            {profile.labels.map((label) => {
              const layer = profile.layers.find((candidate) => candidate.id === label.layerId);
              const entry = resolveEntry(profile, label.lithologyKey);
              return (
                <text
                  key={label.id}
                  data-geometry-id={`geo-label-${label.id}`}
                  data-lithology-label={label.id}
                  data-layer-id={label.layerId}
                  x={label.x}
                  y={label.y}
                  textAnchor="middle"
                  className="lithology-label"
                >
                  <tspan x={label.x} dy="0">
                    {entry?.code ?? label.fallbackText}
                  </tspan>
                  <tspan x={label.x} dy="18" className="lithology-label-name">
                    {entry?.name ?? layer?.name ?? '图例同步中'}
                  </tspan>
                </text>
              );
            })}
          </g>

          {state.legendEnabled && state.legendStatus === 'ready' && bundle && (
            <g data-legend-overlay>
              {profile.layers.map((layer) => {
                const entry = resolveEntry(profile, layer.lithologyKey);
                const asset = resolveAsset(entry);
                if (!entry || !asset) return null;
                return (
                  <g
                    key={`symbol-${layer.id}`}
                    data-geometry-id={`geo-symbol-${layer.id}`}
                    transform={`translate(${layer.symbolPosition.x} ${layer.symbolPosition.y})`}
                  >
                    <image
                      data-profile-symbol
                      data-layer-id={layer.id}
                      data-entry-key={entry.key}
                      data-content-hash={asset.hash}
                      data-legend-content-id={bundle.manifest.contentId}
                      href={asset.blobUrl}
                      x={-15}
                      y={-15}
                      width="30"
                      height="30"
                    >
                      <title>{`${entry.code} ${entry.name}`}</title>
                    </image>
                  </g>
                );
              })}
            </g>
          )}

          <g data-marks-layer>
            {laidMarks.map((laid) => {
              const { mark } = laid;
              return (
                <g
                  key={mark.occurrenceId}
                  data-geometry-id={`geo-marker-${mark.occurrenceId}`}
                  data-marker-occurrence={mark.occurrenceId}
                  data-marker-group={mark.groupId}
                  data-record-no={mark.recordNo}
                  transform={`translate(${laid.x.toFixed(2)} ${laid.y.toFixed(2)})`}
                >
                  {laid.duplicated && (
                    <line
                      data-marker-leader
                      x1="0"
                      y1="0"
                      x2={(laid.anchorX - laid.x).toFixed(2)}
                      y2={(laid.anchorY - laid.y).toFixed(2)}
                      stroke="#5d4037"
                      strokeWidth="1.6"
                      strokeDasharray="4 3"
                    />
                  )}
                  <circle data-marker-dot r="8" fill="#c62828" stroke="#ffffff" strokeWidth="2.5" />
                  <text data-marker-label x="0" y="-15" textAnchor="middle" className="marker-label">
                    {`${mark.markerCode}#${mark.duplicateIndex + 1}`}
                  </text>
                  <title>{`${mark.recordNo} ${mark.occurrenceId} ${mark.note}`}</title>
                </g>
              );
            })}
          </g>
        </g>
      </g>
    </svg>
  );
}

function LegendPanel() {
  const state = useSyncExternalStore(workbench.subscribe, workbench.getSnapshot);
  const bundle = state.legend;
  const profile = state.profile;

  return (
    <section className="legend-panel card" data-testid="legend-panel" aria-labelledby="legend-panel-title">
      <div className="panel-heading">
        <h2 id="legend-panel-title">当前图例</h2>
        <span className={`status-pill status-pill--${state.legendStatus}`} data-testid="legend-status">
          {state.legendStatus === 'ready' ? bundle?.manifest.version ?? '已就绪' : state.legendStatus === 'error' ? '加载失败' : '同步中'}
        </span>
      </div>
      <div data-testid="legend-version" className="legend-version-line" data-legend-content-id={bundle?.manifest.contentId ?? ''}>
        {bundle ? `${bundle.manifest.title} · ${bundle.manifest.version}` : '正在读取同名图例资源…'}
      </div>

      {state.legendStatus === 'error' && (
        <div className="inline-error" role="alert">
          <p>{state.legendError}</p>
          <button type="button" className="button button--small" onClick={() => void workbench.loadLegend('reload')}>
            重试图例
          </button>
        </div>
      )}

      {!bundle && state.legendStatus !== 'error' && (
        <div className="legend-skeleton" data-testid="legend-loading" aria-busy="true">
          {Array.from({ length: 6 }, (_, index) => (
            <div className="legend-skeleton-row" key={index}>
              <span />
              <span />
            </div>
          ))}
          <p>校验新图例映射期间不显示未确认符号。</p>
        </div>
      )}

      {bundle && (
        <ul className="legend-items" data-testid="legend-items">
          {bundle.manifest.entries.map((entry) => {
            const asset = bundle.assets.get(entry.symbolPath);
            const mappedLayers = profile?.layers
              .filter((layer) => (bundle.manifest.mappings[layer.lithologyKey] ?? layer.lithologyKey) === entry.key)
              .map((layer) => layer.id) ?? [];
            return (
              <li
                key={entry.key}
                className="legend-item"
                data-testid={`legend-item-${entry.key}`}
                data-legend-item={entry.key}
                data-unit-code={entry.code}
                data-symbol-path={entry.symbolPath}
                data-legend-content-id={bundle.manifest.contentId}
              >
                <img
                  className="legend-symbol"
                  data-legend-symbol
                  data-testid={`legend-symbol-${entry.key}`}
                  data-content-hash={asset?.hash ?? ''}
                  data-legend-content-id={bundle.manifest.contentId}
                  src={asset?.blobUrl}
                  width="42"
                  height="42"
                  alt={`${entry.code} ${entry.name} 图例符号`}
                />
                <div className="legend-item-text">
                  <div className="legend-item-title">
                    <strong>{entry.code}</strong>
                    <span className="color-swatch" style={{ backgroundColor: entry.color }} aria-hidden="true" />
                    {entry.replaced && <span className="replaced-tag">本版替换</span>}
                  </div>
                  <div className="legend-item-name">{entry.name}</div>
                  <div className="legend-item-mapping" data-mapped-layers={mappedLayers.join(',')}>
                    剖面映射：{mappedLayers.length > 0 ? mappedLayers.join('、') : '当前资料未使用'}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function MarkerList() {
  const state = useSyncExternalStore(workbench.subscribe, workbench.getSnapshot);
  const marks = state.profile?.marks ?? [];
  return (
    <section className="marker-panel card" data-testid="marker-list" aria-labelledby="marker-list-title">
      <div className="panel-heading">
        <h2 id="marker-list-title">重复标记逐条清单</h2>
        <span className="count-badge" data-testid="marker-count">{marks.length} 条</span>
      </div>
      {marks.length === 0 ? (
        <p className="empty-marker-text" data-testid="marker-empty">当前剖面没有重复标记记录。</p>
      ) : (
        <ol className="marker-rows">
          {marks.map((mark) => (
            <li
              key={mark.occurrenceId}
              className="marker-row"
              data-testid={`marker-row-${mark.recordNo}`}
              data-marker-row={mark.occurrenceId}
              data-marker-group={mark.groupId}
              data-record-no={mark.recordNo}
            >
              <div className="marker-row-head">
                <strong>{mark.recordNo}</strong>
                <span className="marker-occurrence">{mark.occurrenceId}</span>
              </div>
              <div className="marker-row-meta">
                <span>编号 {mark.markerCode}</span>
                <span>第 {mark.sequence} 条发生</span>
                <span>同组 {mark.duplicateCount} 份</span>
              </div>
              <p className="marker-row-note">{mark.note}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export default function ProfilePage() {
  const state = useSyncExternalStore(workbench.subscribe, workbench.getSnapshot);
  const profile = state.profile;

  return (
    <div className="profile-page" data-testid="profile-page">
      <div className="workbench-toolbar card" role="toolbar" aria-label="剖面工作台工具">
        <div className="dataset-tabs" role="tablist" aria-label="剖面资料边界形态">
          {(['single-segment', 'empty-profile', 'duplicate-marks'] as const).map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              className={`dataset-tab ${state.profileId === id ? 'is-active' : ''}`}
              data-testid={`profile-tab-${id}`}
              data-profile-id={id}
              aria-selected={state.profileId === id}
              onClick={() => workbench.setProfile(id)}
            >
              {PROFILE_TITLES[id]}
            </button>
          ))}
        </div>

        <div className="scale-control" aria-label="比例尺档位">
          <button type="button" className="button button--icon" data-testid="zoom-out" aria-label="缩小比例尺" onClick={() => workbench.setScaleIndex(Math.max(0, state.scaleIndex - 1))}>
            −
          </button>
          <div className="scale-tiers">
            {(profile?.scaleLevels ?? []).map((level) => (
              <button
                key={level.id}
                type="button"
                className={`scale-tier ${state.scaleIndex === level.index ? 'is-active' : ''}`}
                data-testid={`scale-tier-${level.index}`}
                data-scale-index={level.index}
                aria-pressed={state.scaleIndex === level.index}
                onClick={() => workbench.setScaleIndex(level.index)}
              >
                {level.label}
              </button>
            ))}
          </div>
          <button type="button" className="button button--icon" data-testid="zoom-in" aria-label="放大比例尺" onClick={() => workbench.setScaleIndex(Math.min((profile?.scaleLevels.length ?? 5) - 1, state.scaleIndex + 1))}>
            +
          </button>
          <span className="scale-readout" data-testid="scale-readout" aria-live="polite">
            {profile?.scaleLevels[state.scaleIndex]?.label ?? '—'}
          </span>
        </div>

        <div className="toolbar-actions">
          <button
            type="button"
            className={`button legend-toggle ${state.legendEnabled ? 'is-on' : 'is-off'}`}
            data-testid="legend-toggle"
            aria-pressed={state.legendEnabled}
            onClick={() => workbench.toggleLegend()}
          >
            <span className="toggle-track" aria-hidden="true"><span className="toggle-thumb" /></span>
            图例叠加：<strong data-testid="legend-toggle-state">{state.legendEnabled ? '开' : '关'}</strong>
          </button>
          <button type="button" className="button button--ghost" data-testid="legend-resync" onClick={() => void workbench.loadLegend('reload')}>
            重新校验图例
          </button>
        </div>
      </div>

      {state.profileError && (
        <div className="page-error card" role="alert">
          <strong>剖面资料加载失败：</strong>{state.profileError}
          <button type="button" className="button button--small" onClick={() => void workbench.loadProfile(state.profileId)}>重试</button>
        </div>
      )}

      <div className="workbench-grid">
        <section className="map-card card" aria-label="剖面图幅">
          <div className="map-card-head">
            <div>
              <h1 data-testid="profile-title">{profile?.title ?? '剖面工作台'}</h1>
              <p>{profile?.description ?? '正在载入本地剖面资料。'}</p>
            </div>
            <div className="map-meta" data-testid="map-meta">
              <span>岩性层 <strong>{profile?.layers.length ?? 0}</strong></span>
              <span>标注 <strong>{profile?.labels.length ?? 0}</strong></span>
              <span>标记 <strong>{profile?.marks.length ?? 0}</strong></span>
            </div>
          </div>
          <div className="map-canvas" data-testid="map-canvas">
            <ProfileMap />
            {profile && profile.layers.length === 0 && (
              <div className="empty-profile-overlay" data-testid="empty-profile-state" role="status">
                <div className="empty-icon" aria-hidden="true">∅</div>
                <h2>空剖面图幅</h2>
                <p>该资料没有岩性线段或标注；图框、缩放与图例开关仍可正常使用。</p>
                <button type="button" className="button" onClick={() => workbench.setProfile('single-segment')}>
                  打开单线段剖面
                </button>
              </div>
            )}
            {state.profileStatus === 'loading' && profile && (
              <div className="map-refresh-badge" data-testid="profile-switch-loading">正在切换资料…</div>
            )}
          </div>
          <div className="map-statusbar" data-testid="map-status">
            <span>状态：{state.ready ? '完整可交互' : '绘制中'}</span>
            <span>档位：{profile?.scaleLevels[state.scaleIndex]?.label ?? '—'}</span>
            <span>图例：{state.legend?.manifest.version ?? state.legendStatus}</span>
            <span className="status-spacer" />
            <span>确定性坐标投影 · 返回同档位几何一致</span>
          </div>
        </section>

        <aside className="side-panel">
          <LegendPanel />
          <MarkerList />
        </aside>
      </div>
    </div>
  );
}
