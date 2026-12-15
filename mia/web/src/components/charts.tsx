import { useEffect, useRef } from 'react';
import type { Data, Layout } from 'plotly.js-dist-min';
import type PlotlyNs from 'plotly.js-dist-min';
import { num, plotText } from '../lib/format';

export type Point = { t: number; y: number | null | undefined };
export type Series = { name: string; points: Point[]; color?: string };
export type BarItem = { label: string; sub?: string; value: number | null | undefined; lo?: number | null; hi?: number | null };

/* Colours come from the stylesheet variables so charts follow the light and dark themes. */
function cssVar(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function palette() {
  return {
    c: [1, 2, 3, 4, 5].map((i) => cssVar(`--c${i}`, '#1f5fbf')),
    ink: cssVar('--ink', '#15191f'),
    muted: cssVar('--muted', '#5b6573'),
    line: cssVar('--line', '#d9dee6'),
    zero: cssVar('--zero', '#8a94a3'),
    pos: cssVar('--bar-pos', '#2f7fd8'),
    neg: cssVar('--bar-neg', '#c2410c'),
    ci: cssVar('--ci', '#15191f'),
  };
}

const finite = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/* Plotly is large, so it is fetched the first time a chart renders rather than with the dashboard shell. */
let plotlyModule: Promise<typeof PlotlyNs> | null = null;
function loadPlotly(): Promise<typeof PlotlyNs> {
  plotlyModule ??= import('plotly.js-basic-dist-min').then((m) => m.default);
  return plotlyModule;
}

/* Plotly container. The chart is drawn after mount and removed on unmount. */
export function Plot({ data, layout, height, label }: { data: Data[]; layout: Partial<Layout>; height: number; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let cancelled = false;
    void loadPlotly().then((Plotly) => {
      if (!cancelled) void Plotly.react(el, data, layout, { responsive: true, displayModeBar: false });
    });
    return () => {
      cancelled = true;
    };
  }, [data, layout]);
  useEffect(() => {
    const el = ref.current;
    return () => {
      if (el) void loadPlotly().then((Plotly) => Plotly.purge(el));
    };
  }, []);
  return <div ref={ref} className="plot" role="img" aria-label={label} style={{ height }} />;
}

function baseLayout(height: number, p: ReturnType<typeof palette>, extra: Partial<Layout>): Partial<Layout> {
  return {
    height,
    margin: { l: 64, r: 16, t: 8, b: 36 },
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { color: p.muted, family: 'system-ui, -apple-system, Segoe UI, sans-serif', size: 12 },
    hoverlabel: { bgcolor: p.ink, font: { color: p.line } },
    ...extra,
  };
}

/* Time series. Missing points break the line instead of being drawn as zero. */
export function LineChart({
  series,
  yDigits = 2,
  height = 260,
  empty,
  label,
}: {
  series: Series[];
  yDigits?: number;
  height?: number;
  empty?: string;
  label: string;
}) {
  const drawable = series.some((s) => s.points.some((p) => finite(p.y) && finite(p.t)));
  if (!drawable) return <p className="empty">{empty || 'No plottable values in this window.'}</p>;
  const p = palette();
  const data: Data[] = series.map((s, i) => ({
    type: 'scatter',
    mode: 'lines',
    name: plotText(s.name),
    x: s.points.map((pt) => (finite(pt.t) ? new Date(pt.t) : null)),
    y: s.points.map((pt) => (finite(pt.y) ? pt.y : null)),
    line: { color: s.color || p.c[i % p.c.length], width: 1.6 },
    connectgaps: false,
    hovertemplate: `%{x|%Y-%m-%d}  %{y:,.${yDigits}f}<extra>${plotText(s.name)}</extra>`,
  }));
  const layout = baseLayout(height, p, {
    showlegend: series.length > 1,
    legend: { orientation: 'h', y: -0.18, font: { color: p.ink } },
    xaxis: { type: 'date', gridcolor: p.line, linecolor: p.line, zeroline: false },
    yaxis: { gridcolor: p.line, zerolinecolor: p.zero, tickformat: `,.${yDigits}f`, automargin: true },
    hovermode: 'x unified',
  });
  return <Plot data={data} layout={layout} height={height} label={label} />;
}

/* Horizontal bars with optional low and high bounds. Items keep their order, top to bottom. */
export function BarChart({
  items,
  fmt = (v: number) => num(v, 3),
  label,
  empty,
}: {
  items: BarItem[];
  fmt?: (v: number) => string;
  label: string;
  empty?: string;
}) {
  if (!items.length) return <p className="empty">{empty || 'No rows to chart.'}</p>;
  const p = palette();
  const pos = items.map((_, i) => i);
  const names = items.map((it) => {
    const base = plotText(it.label) + (it.sub ? `  ·  ${plotText(it.sub)}` : '');
    return finite(it.value) ? base : `${base}  (no value)`;
  });
  const values = items.map((it) => (finite(it.value) ? it.value : null));
  const hasBounds = items.some((it) => finite(it.lo) && finite(it.hi));
  const error_x = hasBounds
    ? {
        type: 'data' as const,
        symmetric: false,
        array: items.map((it) => (finite(it.hi) && finite(it.value) ? it.hi - it.value : 0)),
        arrayminus: items.map((it) => (finite(it.lo) && finite(it.value) ? it.value - it.lo : 0)),
        color: p.ci,
        thickness: 1.5,
        width: 4,
      }
    : undefined;
  const data: Data[] = [
    {
      type: 'bar',
      orientation: 'h',
      x: values,
      y: pos,
      marker: { color: values.map((v) => ((v ?? 0) < 0 ? p.neg : p.pos)) },
      error_x,
      text: values.map((v) => (finite(v) ? fmt(v) : '')),
      textposition: 'outside',
      cliponaxis: false,
      hovertemplate: '%{text}<extra></extra>',
    } as Data,
  ];
  const layout = baseLayout(Math.max(180, 34 * items.length + 70), p, {
    margin: { l: 8, r: 64, t: 8, b: 30 },
    xaxis: { gridcolor: p.line, zerolinecolor: p.zero, tickformat: ',.2f', automargin: true },
    yaxis: {
      tickmode: 'array',
      tickvals: pos,
      ticktext: names,
      autorange: 'reversed',
      automargin: true,
      showgrid: false,
      zeroline: false,
    },
    bargap: 0.35,
  });
  return <Plot data={data} layout={layout} height={Math.max(180, 34 * items.length + 70)} label={label} />;
}
