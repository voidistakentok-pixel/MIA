import type { ReactNode } from 'react';
import { missing, label } from '../lib/format';
import type { Load } from '../lib/useLoad';

export function Card({ title, children }: { title?: string; children?: ReactNode }) {
  return (
    <section className="card">
      {title ? <h3>{title}</h3> : null}
      {children}
    </section>
  );
}

export const Sub = ({ children }: { children: ReactNode }) => <p className="sub">{children}</p>;

export const Empty = ({ text }: { text?: string }) => <p className="empty">{text || 'No rows.'}</p>;

export type NoticeKind = 'info' | 'error' | 'blocked' | 'warn' | 'good';

export function Notice({ kind = 'info', title, body }: { kind?: NoticeKind; title?: string; body?: ReactNode }) {
  return (
    <div className={`notice ${kind}`} role={kind === 'error' ? 'alert' : 'note'}>
      {title ? <strong>{title}</strong> : null}
      {body ? <p>{body}</p> : null}
    </div>
  );
}

/* Error for a view that failed to load. The text is the API's message only. */
export const ErrorNotice = ({ error, title }: { error: string; title?: string }) => (
  <Notice kind="error" title={title || 'This view could not load'} body={error} />
);

/* Error for one part of a view (a settled request that failed). */
export const PartError = ({ failure, title }: { failure: { __error: string }; title?: string }) => (
  <Notice kind="error" title={title || 'Part of this view could not load'} body={failure.__error} />
);

/* Gap notices come from /api/dashboard/status. Blocked areas state the reason, not a guess. */
export function GapNotices({
  status,
  pattern,
  fallbackTitle,
  fallbackBody,
}: {
  status: { gaps?: { area: string; state: string; detail: string }[] } | null | undefined;
  pattern: RegExp;
  fallbackTitle: string;
  fallbackBody: string;
}) {
  const gaps = ((status && status.gaps) || []).filter((g) => pattern.test(g.area));
  if (!gaps.length) return <Notice kind="info" title={fallbackTitle} body={fallbackBody} />;
  return (
    <>
      {gaps.map((g) => (
        <Notice key={g.area} kind="blocked" title={`${g.area}: ${label(g.state)}`} body={g.detail} />
      ))}
    </>
  );
}

export type Kpi = { label: string; value: ReactNode; note?: string };
export function Kpis({ items }: { items: Kpi[] }) {
  return (
    <div className="kpis">
      {items.map((it) => (
        <div className="kpi" key={it.label}>
          <span className="kpi-label">{it.label}</span>
          <span className="kpi-value">{it.value == null || it.value === '' ? '—' : it.value}</span>
          {it.note ? <span className="kpi-note">{it.note}</span> : null}
        </div>
      ))}
    </div>
  );
}

export type Tone = 'good' | 'bad' | 'warn' | 'neutral';
/* Pills show a status as text, so colour is never the only signal. */
export function Pill({ text, tone }: { text: unknown; tone?: Tone }) {
  return <span className={`pill ${tone || 'neutral'}`}>{missing(text) || text === '' ? '—' : label(text)}</span>;
}

export function statusTone(s: unknown): Tone {
  const v = String(s || '').toLowerCase();
  if (['validated', 'ok', 'pass', 'computed', 'succeeded', 'completed', 'confirmed', 'passed'].includes(v)) return 'good';
  if (['failed', 'error', 'rejected', 'degraded', 'fail'].includes(v)) return 'bad';
  if (
    ['blocked', 'no_data', 'awaiting data', 'awaiting_data', 'warn', 'inconclusive', 'price_required', 'skipped', 'proposed', 'testing'].includes(v)
  )
    return 'warn';
  return 'neutral';
}

export type Col<R> = {
  label: string;
  key?: string;
  get?: (r: R) => unknown;
  fmt?: (v: any, r: R) => ReactNode;
  num?: boolean;
  cls?: (r: R) => string;
  title?: string;
};

export function DataTable<R extends Record<string, any>>({
  cols,
  rows,
  empty,
  onRow,
  selected,
  rowClass,
  rowKey,
}: {
  cols: Col<R>[];
  rows: R[] | null | undefined;
  empty?: string;
  onRow?: (r: R, i: number) => void;
  selected?: (r: R) => boolean;
  rowClass?: (r: R) => string;
  rowKey?: (r: R, i: number) => string | number;
}) {
  if (!rows || !rows.length) return <Empty text={empty} />;
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.label} scope="col" className={c.num ? 'num' : undefined} title={c.title}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const clickable = typeof onRow === 'function';
            const isSel = !!(selected && selected(r));
            const cls = [isSel ? 'selected' : '', rowClass ? rowClass(r) : ''].filter(Boolean).join(' ');
            return (
              <tr
                key={rowKey ? rowKey(r, i) : i}
                className={cls || undefined}
                tabIndex={clickable ? 0 : undefined}
                aria-selected={clickable ? isSel : undefined}
                onClick={clickable ? () => onRow(r, i) : undefined}
                onKeyDown={
                  clickable
                    ? (e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onRow(r, i);
                        }
                      }
                    : undefined
                }
              >
                {cols.map((c) => {
                  const raw = c.get ? c.get(r) : r[c.key as string];
                  const out = c.fmt ? c.fmt(raw, r) : raw;
                  const cell = missing(out) || out === '' || out === undefined ? '—' : (out as ReactNode);
                  const tdCls = [c.num ? 'num' : '', c.cls ? c.cls(r) : ''].filter(Boolean).join(' ');
                  return (
                    <td key={c.label} className={tdCls || undefined}>
                      {cell}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* Body of a section: loading, error, or the loaded content. */
export function Async<T>({ load, children }: { load: Load<T>; children: (data: T) => ReactNode }) {
  if (load.status === 'loading') return <p className="loading" role="status">Loading…</p>;
  if (load.status === 'error') return <ErrorNotice error={load.error} />;
  return <>{children(load.data)}</>;
}
