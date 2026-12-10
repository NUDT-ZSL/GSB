import type { Exhibit } from '../types';

interface ChartPanelProps {
  exhibit: Exhibit;
  block?: boolean;
}

export default function ChartPanel({ exhibit, block = true }: ChartPanelProps) {
  const { labels, values } = exhibit.chart;
  const width = 760;
  const height = 330;
  const margin = { top: 34, right: 28, bottom: 48, left: 58 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  const rawMax = Math.max(...values);
  const maxValue = Math.ceil(rawMax / 50) * 50;
  const slot = plotWidth / values.length;
  const barWidth = Math.min(58, slot * 0.46);
  const points = values.map((value, index) => {
    const x = margin.left + slot * index + slot / 2;
    const y = margin.top + plotHeight - (value / maxValue) * plotHeight;
    return { x, y, value };
  });
  const linePath = points.map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`).join(' ');
  const gridValues = [0, Math.round(maxValue * 0.25), Math.round(maxValue * 0.5), Math.round(maxValue * 0.75), maxValue];
  const gradientId = `chart-gradient-${exhibit.id}`;

  const svg = (
    <svg className="chart-svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${exhibit.title}分时观展热度图表`}>
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#67e8f9" />
          <stop offset="55%" stopColor="#38bdf8" />
          <stop offset="100%" stopColor="#2563eb" />
        </linearGradient>
        <filter id={`chart-glow-${exhibit.id}`} x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="3" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      {gridValues.map((value) => {
        const y = margin.top + plotHeight - (value / maxValue) * plotHeight;
        return (
          <g key={value}>
            <line x1={margin.left} y1={y} x2={width - margin.right} y2={y} stroke="rgba(148,163,184,0.18)" strokeWidth="1" />
            <text x={margin.left - 12} y={y + 5} textAnchor="end" className="chart-axis-text">{value}</text>
          </g>
        );
      })}
      {points.map((point, index) => {
        const barX = point.x - barWidth / 2;
        const barY = point.y;
        const barHeight = margin.top + plotHeight - barY;
        return (
          <g key={labels[index]}>
            <rect x={barX} y={barY} width={barWidth} height={barHeight} rx="12" fill={`url(#${gradientId})`} />
            <text x={point.x} y={barY - 12} textAnchor="middle" className="chart-value-text">{point.value}</text>
            <text x={point.x} y={height - 18} textAnchor="middle" className="chart-axis-text">{labels[index]}</text>
          </g>
        );
      })}
      <path d={linePath} fill="none" stroke="#fbbf24" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      {points.map((point) => (
        <g key={`point-${point.x}`} filter={`url(#chart-glow-${exhibit.id})`}>
          <circle cx={point.x} cy={point.y} r="7" fill="#fb7185" stroke="#fff7ed" strokeWidth="3" />
        </g>
      ))}
    </svg>
  );

  if (!block) return svg;
  return (
    <section className="chart-card" data-content-block="chart" data-testid="chart">
      <div className="card-head">
        <div>
          <h2>展厅分时段观展热度</h2>
          <p>午后 16 时达到峰值；媒体视图切换应保证图表与说明块始终可读。</p>
        </div>
        <span className="unit-pill">单位：人次</span>
      </div>
      {svg}
    </section>
  );
}
