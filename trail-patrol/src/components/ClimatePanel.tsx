import { useEffect, useMemo, useState } from 'react';
import type { SegmentInfo } from '../data/core';
import { loadClimateCatalog, type ClimateCatalog, type ClimateRecord } from '../data/catalogs';
import { frameLatency } from '../lib/metrics';
import { useFrameMark } from '../lib/useFrameMark';

type Metric = 'rainfall' | 'temperature';

interface ClimatePanelProps {
  segments: SegmentInfo[];
  onClose: () => void;
}

interface MonthlyPoint {
  month: number;
  rainfall: number;
  temperature: number;
  wind: number;
  humidity: number;
  samples: number;
}

function aggregateByMonth(records: ClimateRecord[], segmentId: string): MonthlyPoint[] {
  const monthly = new Map<number, { rainfall: number[]; temperature: number[]; wind: number[]; humidity: number[] }>();
  for (const record of records) {
    if (record.segmentId !== segmentId) continue;
    const bucket = monthly.get(record.month) ?? { rainfall: [], temperature: [], wind: [], humidity: [] };
    bucket.rainfall.push(record.rainfallMm);
    bucket.temperature.push(record.temperatureC);
    bucket.wind.push(record.windKmh);
    bucket.humidity.push(record.humidityPct);
    monthly.set(record.month, bucket);
  }
  return Array.from({ length: 12 }, (_, index) => {
    const month = index + 1;
    const bucket = monthly.get(month);
    const average = (values: number[]) => (values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : 0);
    return {
      month,
      rainfall: bucket ? average(bucket.rainfall) : 0,
      temperature: bucket ? average(bucket.temperature) : 0,
      wind: bucket ? average(bucket.wind) : 0,
      humidity: bucket ? average(bucket.humidity) : 0,
      samples: bucket ? bucket.rainfall.length : 0,
    };
  });
}

function ClimateFacet({ segment, points, metric }: { segment: SegmentInfo; points: MonthlyPoint[]; metric: Metric }) {
  const width = 340;
  const height = 168;
  const paddingLeft = 34;
  const paddingRight = 12;
  const paddingTop = 18;
  const paddingBottom = 28;
  const plotWidth = width - paddingLeft - paddingRight;
  const plotHeight = height - paddingTop - paddingBottom;
  const maxValue = metric === 'rainfall' ? 180 : 28;
  const xForMonth = (month: number) => paddingLeft + ((month - 1) / 11) * plotWidth;
  const yForValue = (value: number) => paddingTop + plotHeight - (value / maxValue) * plotHeight;
  const linePath = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${xForMonth(point.month).toFixed(1)} ${yForValue(metric === 'rainfall' ? point.rainfall : point.temperature).toFixed(1)}`)
    .join(' ');

  return (
  <section className="climate-facet" data-testid="climate-facet" data-segment-id={segment.id}>
    <h3>{segment.order}. {segment.name}<span>{segment.terrain}</span></h3>
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${segment.name}气候${metric === 'rainfall' ? '降雨' : '气温'}分面图`}>
      <line x1={paddingLeft} y1={paddingTop + plotHeight} x2={width - paddingRight} y2={paddingTop + plotHeight} stroke="#9bb3a2" strokeWidth="1" />
      <line x1={paddingLeft} y1={paddingTop} x2={paddingLeft} y2={paddingTop + plotHeight} stroke="#9bb3a2" strokeWidth="1" />
      {[0, 0.5, 1].map((ratio) => {
        const value = maxValue * ratio;
        const y = yForValue(value);
        return (
          <g key={ratio}>
            <line x1={paddingLeft} y1={y} x2={width - paddingRight} y2={y} stroke="#d5e1d7" strokeWidth="1" />
            <text x={paddingLeft - 5} y={y + 4} textAnchor="end" fontSize="10" fill="#5c7265">
              {metric === 'rainfall' ? Math.round(value) : value.toFixed(0)}
            </text>
          </g>
        );
      })}
      {metric === 'rainfall'
        ? points.map((point) => {
            const barWidth = plotWidth / 12 * 0.58;
            const x = xForMonth(point.month) - barWidth / 2;
            const y = yForValue(point.rainfall);
            return <rect key={point.month} x={x} y={y} width={barWidth} height={paddingTop + plotHeight - y} rx="2" fill="#4c93b8" opacity={point.samples ? 0.88 : 0.25} />;
          })
        : (
          <>
            <path d={linePath} fill="none" stroke="#d96b2f" strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round" />
            {points.map((point) => (
              <circle key={point.month} cx={xForMonth(point.month)} cy={yForValue(point.temperature)} r="3.2" fill="#fff" stroke="#d96b2f" strokeWidth="2" />
            ))}
          </>
        )}
      {points.map((point) => (point.month % 2 === 1 ? (
        <text key={point.month} x={xForMonth(point.month)} y={height - 9} textAnchor="middle" fontSize="10" fill="#5c7265">{point.month}月</text>
      ) : null))}
    </svg>
  </section>
  );
}

export default function ClimatePanel({ segments, onClose }: ClimatePanelProps) {
  useFrameMark();
  const [catalog, setCatalog] = useState<ClimateCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [metric, setMetric] = useState<Metric>('rainfall');

  useEffect(() => {
    let cancelled = false;
    loadClimateCatalog()
      .then((value) => !cancelled && setCatalog(value))
      .catch((cause: unknown) => !cancelled && setError(cause instanceof Error ? cause.message : String(cause)));
    return () => {
      cancelled = true;
    };
  }, []);

  const facets = useMemo(() => {
    if (!catalog) return [];
    return segments.map((segment) => ({ segment, points: aggregateByMonth(catalog.records, segment.id) }));
  }, [catalog, segments]);

  return (
    <aside className="side-panel climate-panel" data-testid="climate-panel" aria-label="气候记录分面图">
      <header className="panel-header">
        <div>
          <h2>气候记录分面</h2>
          <p data-testid="climate-count">{catalog ? `${catalog.meta.count} 条记录 · 6 个路段分面` : '正在读取气候记录…'}</p>
        </div>
        <button type="button" className="icon-button" data-testid="panel-close" aria-label="关闭气候面板" onClick={onClose}>×</button>
      </header>
      <div className="climate-toolbar" role="group" aria-label="切换分面指标">
        <button
          type="button"
          className={metric === 'rainfall' ? 'segmented-button is-active' : 'segmented-button'}
          data-testid="climate-metric-rain"
          onClick={() => {
            frameLatency.noteInput('climate-metric-switch', performance.now());
            setMetric('rainfall');
          }}
        >
          降雨 mm
        </button>
        <button
          type="button"
          className={metric === 'temperature' ? 'segmented-button is-active' : 'segmented-button'}
          data-testid="climate-metric-temp"
          onClick={() => {
            frameLatency.noteInput('climate-metric-switch', performance.now());
            setMetric('temperature');
          }}
        >
          气温 ℃
        </button>
      </div>
      {error && <p className="error-state" data-testid="climate-error">气候数据读取失败：{error}</p>}
      {!catalog && !error && <div className="loading-state" data-testid="climate-loading">正在加载气候分面数据…</div>}
      <div className="climate-grid" data-testid="climate-grid">
        {facets.map(({ segment, points }) => (
          <ClimateFacet key={segment.id} segment={segment} points={points} metric={metric} />
        ))}
      </div>
    </aside>
  );
}
