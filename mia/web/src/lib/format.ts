/* Formatting. Absent values render as an em dash, never as zero. */
export type Row = Record<string, any>;

export const missing = (v: unknown): boolean =>
  v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v));

export function num(v: unknown, digits = 2): string {
  if (missing(v)) return '—';
  return Number(v).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function int(v: unknown): string {
  if (missing(v)) return '—';
  return Number(v).toLocaleString('en-US', { maximumFractionDigits: 0 });
}

export function pct(v: unknown, digits = 2): string {
  if (missing(v)) return '—';
  return `${(Number(v) * 100).toFixed(digits)}%`;
}

export function signed(v: unknown, digits = 2): string {
  if (missing(v)) return '—';
  const n = Number(v);
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}`;
}

export function pval(v: unknown): string {
  if (missing(v)) return '—';
  const n = Number(v);
  return n < 0.001 ? n.toExponential(1) : n.toFixed(3);
}

export function money(v: unknown): string {
  if (missing(v)) return '—';
  const n = Number(v);
  const a = Math.abs(n);
  const [unit, div] = a >= 1e12 ? ['tn', 1e12] : a >= 1e9 ? ['bn', 1e9] : a >= 1e6 ? ['m', 1e6] : ['', 1];
  return `${(n / div).toLocaleString('en-US', { maximumFractionDigits: 2 })}${unit}`;
}

export const date = (s: unknown): string => (s ? String(s).slice(0, 10) : '—');
export const dt = (s: unknown): string => (s ? String(s).replace('T', ' ').slice(0, 16) : '—');
export const label = (s: unknown): string => (s ? String(s).replace(/_/g, ' ') : '—');
export const toMs = (s: unknown): number => Date.parse(String(s).length === 10 ? `${s}T00:00:00Z` : String(s));

/* Any stored value as text. Used for free-form detail tables. */
export function fmtAny(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'number') return Number.isInteger(v) ? int(v) : num(v, Math.abs(v) < 1 ? 4 : 2);
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  if (Array.isArray(v)) return v.length ? v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : fmtAny(x))).join(', ') : '—';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/* Plotly renders text through its own SVG pipeline. Angle brackets are removed from labels. */
export const plotText = (s: unknown): string => String(s ?? '').replace(/[<>]/g, '');
