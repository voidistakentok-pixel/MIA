import { useEffect, useRef } from 'react';
import {
  ColorType,
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  type CandlestickData,
  type HistogramData,
  type IChartApi,
  type ISeriesApi,
  type LineData,
  type Time,
} from 'lightweight-charts';
import { num } from '../lib/format';

export type Candle = { time: Time; open: number; high: number; low: number; close: number };
export type Volume = { time: Time; value: number; up: boolean };
export type Point = { time: Time; value: number };

export type ChartProps = {
  label: string;
  height: number;
  /* Actual candles, oldest first. */
  candles: Candle[];
  volume: Volume[];
  /* Forecast candles, drawn after the actual ones in a translucent blue. */
  forecast: Candle[];
  /* Up to two dotted guide lines, e.g. the 95% band. */
  guides: Point[][];
  /* Per-second mode shows seconds on the time axis. Fixed for the life of the chart. */
  seconds: boolean;
  /* Minute mode shows hours and minutes on the time axis. Ignored when `seconds` is set. */
  minutes?: boolean;
  /* The view is refitted to the data when this changes. */
  fitKey: string;
};

/* Colours match TradingView (green up, red down). The forecast is blue so it never reads as actual price. */
const UP = '#26a69a';
const DOWN = '#ef5350';
const PROJ = '#2962ff';
const UP_VOLUME = 'rgba(38, 166, 154, 0.5)';
const DOWN_VOLUME = 'rgba(239, 83, 80, 0.5)';
const GRID = 'rgba(138, 148, 163, 0.14)';

const pad = (n: number) => String(n).padStart(2, '0');

/* Times are shown in the viewer's local time zone. Date-only times are business days and pass through. */
export function stamp(t: Time, seconds: boolean): string {
  if (typeof t === 'number') {
    const d = new Date(t * 1000);
    return seconds
      ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
      : d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  if (typeof t === 'string') return t;
  return `${t.year}-${pad(t.month)}-${pad(t.day)}`;
}

/* Clock-only label for intraday tick marks: HH:MM, or HH:MM:SS when `withSeconds` is set. */
export function clockLabel(t: Time, withSeconds: boolean): string {
  if (typeof t !== 'number') return stamp(t, false);
  return new Date(t * 1000).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: withSeconds ? '2-digit' : undefined,
  });
}

/* Chart colours follow the stylesheet so the chart matches the light and dark themes. */
function palette() {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return { bg: v('--panel', '#ffffff'), muted: v('--muted', '#5b6573'), ink: v('--ink', '#15191f') };
}

type Refs = {
  chart: IChartApi;
  actual: ISeriesApi<'Candlestick'>;
  projected: ISeriesApi<'Candlestick'>;
  volume: ISeriesApi<'Histogram'>;
  guides: ISeriesApi<'Line'>[];
  legend: string;
  fitted: string | null;
};

function legendFor(prefix: string, t: Time, d: CandlestickData<Time>, seconds: boolean): string {
  return `${prefix} ${stamp(t, seconds)}   O ${num(d.open)}   H ${num(d.high)}   L ${num(d.low)}   C ${num(d.close)}`;
}

/* A TradingView-style chart: candles, volume, a translucent forecast overlay and an OHLC legend. */
export function TradingChart({ label, height, candles, volume, forecast, guides, seconds, minutes = false, fitKey }: ChartProps) {
  const intraday = seconds || minutes;
  const wrap = useRef<HTMLDivElement>(null);
  const legend = useRef<HTMLDivElement>(null);
  const refs = useRef<Refs | null>(null);
  const latest = useRef<{ candles: Candle[]; forecast: Candle[] }>({ candles, forecast });
  latest.current = { candles, forecast };

  /* The chart is created once per mount. `seconds` is fixed per panel, so it is read at mount. */
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const p = palette();
    const chart = createChart(el, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: p.bg },
        textColor: p.muted,
        fontFamily: 'system-ui, -apple-system, Segoe UI, sans-serif',
        fontSize: 12,
      },
      grid: { vertLines: { color: GRID }, horzLines: { color: GRID } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.06, bottom: 0.26 } },
      timeScale: {
        borderVisible: false,
        timeVisible: intraday,
        secondsVisible: seconds,
        rightOffset: 4,
        tickMarkFormatter: intraday ? (t: Time) => clockLabel(t, seconds) : undefined,
      },
      localization: { timeFormatter: (t: Time) => stamp(t, seconds) },
    });
    const actual = chart.addSeries(CandlestickSeries, {
      upColor: UP,
      downColor: DOWN,
      borderUpColor: UP,
      borderDownColor: DOWN,
      wickUpColor: UP,
      wickDownColor: DOWN,
    });
    /* Forecast candles: hollow when the projected close is higher, solid when lower. */
    const projected = chart.addSeries(CandlestickSeries, {
      upColor: 'rgba(41, 98, 255, 0.18)',
      downColor: 'rgba(41, 98, 255, 0.75)',
      borderUpColor: PROJ,
      borderDownColor: PROJ,
      wickUpColor: PROJ,
      wickDownColor: PROJ,
      lastValueVisible: false,
      priceLineVisible: false,
    });
    const volume = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 }, visible: false });
    const guides = [0, 1].map(() =>
      chart.addSeries(LineSeries, {
        color: PROJ,
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        lastValueVisible: false,
        priceLineVisible: false,
        crosshairMarkerVisible: false,
      })
    );
    const self: Refs = { chart, actual, projected, volume, guides, legend: '', fitted: null };
    refs.current = self;

    chart.subscribeCrosshairMove((param) => {
      const box = legend.current;
      if (!box) return;
      if (!param.time) {
        box.textContent = self.legend;
        return;
      }
      const a = param.seriesData.get(actual) as CandlestickData<Time> | undefined;
      const f = param.seriesData.get(projected) as CandlestickData<Time> | undefined;
      if (a) box.textContent = legendFor('', param.time, a, seconds).trim();
      else if (f) box.textContent = legendFor('Forecast', param.time, f, seconds);
    });

    /* Follow the theme when the user switches it. */
    const observer = new MutationObserver(() => {
      const next = palette();
      chart.applyOptions({ layout: { background: { type: ColorType.Solid, color: next.bg }, textColor: next.muted } });
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

    return () => {
      observer.disconnect();
      chart.remove();
      refs.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const r = refs.current;
    if (!r) return;
    r.actual.setData(candles as CandlestickData<Time>[]);
    r.projected.setData(forecast as CandlestickData<Time>[]);
    r.volume.setData(
      volume.map((v) => ({ time: v.time, value: v.value, color: v.up ? UP_VOLUME : DOWN_VOLUME }) as HistogramData<Time>)
    );
    r.guides.forEach((series, i) => series.setData((guides[i] ?? []) as LineData<Time>[]));

    const last = candles[candles.length - 1];
    r.legend = last ? legendFor('', last.time, last, seconds).trim() : '';
    if (legend.current) legend.current.textContent = r.legend;

    if ((candles.length || forecast.length) && r.fitted !== fitKey) {
      r.chart.timeScale().fitContent();
      r.fitted = fitKey;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candles, volume, forecast, guides, fitKey]);

  return (
    <div style={{ position: 'relative', height }} role="img" aria-label={label}>
      <div ref={wrap} style={{ position: 'absolute', inset: 0 }} />
      <div
        ref={legend}
        aria-hidden="true"
        style={{
          position: 'absolute',
          top: 6,
          left: 10,
          fontSize: 12,
          pointerEvents: 'none',
          color: palette().ink,
          whiteSpace: 'nowrap',
          fontVariantNumeric: 'tabular-nums',
        }}
      />
    </div>
  );
}
