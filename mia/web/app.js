/* Market Intelligence AI: core helpers, API client, charts, router and theme.
 * No build step and no framework. Every value from the API is written with textContent,
 * never innerHTML, so stored text cannot inject markup. Sections live in sections.js. */
(function () {
  'use strict';

  const M = (window.MIA = { sections: [], token: 0 });
  const SVG_NS = 'http://www.w3.org/2000/svg';

  /* ---------- DOM ---------- */
  function append(el, child) {
    if (child == null || child === false) return;
    if (Array.isArray(child)) child.forEach((c) => append(el, c));
    else if (child instanceof Node) el.appendChild(child);
    else el.appendChild(document.createTextNode(String(child)));
  }

  M.h = function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : String(v));
    }
    kids.forEach((c) => append(el, c));
    return el;
  };

  M.svg = function svg(tag, attrs) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v != null) el.setAttribute(k, String(v));
    }
    return el;
  };

  /* ---------- API ---------- */
  M.qs = function qs(params) {
    const parts = [];
    for (const [k, v] of Object.entries(params || {})) {
      if (v == null || v === '') continue;
      parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(v)}`);
    }
    return parts.length ? `?${parts.join('&')}` : '';
  };

  /* The API key (when the deployment requires one) lives in sessionStorage for this tab only. */
  const KEY_STORE = 'mia_api_key';
  M.apiKey = function apiKey() {
    try {
      return sessionStorage.getItem(KEY_STORE) || '';
    } catch (e) {
      return '';
    }
  };

  M.askForKey = function askForKey() {
    const slot = document.getElementById('auth-slot');
    if (!slot || slot.childElementCount) return;
    const input = M.h('input', { type: 'password', name: 'api-key', autocomplete: 'off', required: true, 'aria-label': 'API key' });
    const form = M.h(
      'form',
      {
        class: 'key-form',
        onsubmit: (ev) => {
          ev.preventDefault();
          try {
            sessionStorage.setItem(KEY_STORE, input.value.trim());
          } catch (e) {
            /* storage unavailable: the reload below will ask again */
          }
          window.location.reload();
        },
      },
      M.h('span', { class: 'muted' }, 'This deployment requires an API key.'),
      input,
      M.h('button', { class: 'btn', type: 'submit' }, 'Use key')
    );
    slot.replaceChildren(form);
    input.focus();
  };

  M.api = async function api(path, opts) {
    const o = opts || {};
    const init = { method: o.method || 'GET', headers: { Accept: 'application/json' } };
    const key = M.apiKey();
    if (key) init.headers['X-API-Key'] = key;
    if (o.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(o.body);
    }
    const res = await fetch(path, init);
    if (res.status === 401) M.askForKey();
    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (e) {
      data = text;
    }
    if (!res.ok) {
      const detail = data && data.detail;
      let msg = `HTTP ${res.status}`;
      if (typeof detail === 'string') msg = detail;
      else if (Array.isArray(detail)) msg = detail.map((d) => d.msg).join('; ');
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return data;
  };

  /* ---------- formatting (absent values render as an em dash, never as zero) ---------- */
  const missing = (v) => v === null || v === undefined || (typeof v === 'number' && !isFinite(v));
  M.num = function num(v, digits) {
    if (missing(v)) return '—';
    const d = digits == null ? 2 : digits;
    return Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  };
  M.int = (v) => (missing(v) ? '—' : Number(v).toLocaleString('en-US', { maximumFractionDigits: 0 }));
  M.pct = function pct(v, digits) {
    if (missing(v)) return '—';
    const d = digits == null ? 2 : digits;
    return `${(Number(v) * 100).toFixed(d)}%`;
  };
  M.signed = function signed(v, digits) {
    if (missing(v)) return '—';
    const d = digits == null ? 2 : digits;
    const n = Number(v);
    return `${n > 0 ? '+' : ''}${n.toFixed(d)}`;
  };
  M.pval = function pval(v) {
    if (missing(v)) return '—';
    const n = Number(v);
    return n < 0.001 ? n.toExponential(1) : n.toFixed(3);
  };
  M.money = function money(v) {
    if (missing(v)) return '—';
    const n = Number(v);
    const a = Math.abs(n);
    const unit = a >= 1e12 ? ['tn', 1e12] : a >= 1e9 ? ['bn', 1e9] : a >= 1e6 ? ['m', 1e6] : ['', 1];
    return `${(n / unit[1]).toLocaleString('en-US', { maximumFractionDigits: 2 })}${unit[0]}`;
  };
  M.date = (s) => (s ? String(s).slice(0, 10) : '—');
  M.dt = (s) => (s ? String(s).replace('T', ' ').slice(0, 16) : '—');
  M.label = (s) => (s ? String(s).replace(/_/g, ' ') : '—');
  M.toMs = (s) => Date.parse(String(s).length === 10 ? `${s}T00:00:00Z` : s);

  /* ---------- state helpers ---------- */
  M.empty = (text) => M.h('p', { class: 'empty' }, text || 'No rows.');

  M.notice = function notice(kind, title, body) {
    return M.h(
      'div',
      { class: `notice ${kind || 'info'}`, role: kind === 'error' ? 'alert' : 'note' },
      title ? M.h('strong', null, title) : null,
      body ? M.h('p', null, body) : null
    );
  };

  /* Gap notices come from /api/dashboard/status. Blocked areas state the reason, not a guess. */
  M.gapNotices = function gapNotices(status, pattern, fallbackTitle, fallbackBody) {
    const re = new RegExp(pattern, 'i');
    const gaps = ((status && status.gaps) || []).filter((g) => re.test(g.area));
    if (!gaps.length) return [M.notice('info', fallbackTitle, fallbackBody)];
    return gaps.map((g) => M.notice('blocked', `${g.area}: ${M.label(g.state)}`, g.detail));
  };

  M.kpis = function kpis(items) {
    return M.h(
      'div',
      { class: 'kpis' },
      items.map((it) =>
        M.h(
          'div',
          { class: 'kpi' },
          M.h('span', { class: 'kpi-label' }, it.label),
          M.h('span', { class: 'kpi-value' }, it.value == null ? '—' : String(it.value)),
          it.note ? M.h('span', { class: 'kpi-note' }, it.note) : null
        )
      )
    );
  };

  M.card = (title, ...kids) => M.h('section', { class: 'card' }, title ? M.h('h3', null, title) : null, kids);

  M.sub = (text) => M.h('p', { class: 'sub' }, text);

  /* Tables: cols = [{label, key | get(row), fmt(value,row), num, cls(row)}]. */
  M.table = function table(cols, rows, opts) {
    const o = opts || {};
    if (!rows || !rows.length) return M.empty(o.empty);
    const thead = M.h(
      'thead',
      null,
      M.h(
        'tr',
        null,
        cols.map((c) => M.h('th', { scope: 'col', class: c.num ? 'num' : null, title: c.title }, c.label))
      )
    );
    const tbody = M.h(
      'tbody',
      null,
      rows.map((r, i) => {
        const clickable = typeof o.onRow === 'function';
        const selected = o.selected && o.selected(r);
        const cls = [selected ? 'selected' : null, o.rowClass ? o.rowClass(r) : null].filter(Boolean).join(' ');
        return M.h(
          'tr',
          {
            class: cls || null,
            tabindex: clickable ? '0' : null,
            'aria-selected': clickable ? String(!!selected) : null,
            onclick: clickable ? () => o.onRow(r, i) : null,
            onkeydown: clickable
              ? (e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    o.onRow(r, i);
                  }
                }
              : null,
          },
          cols.map((c) => {
            const raw = c.get ? c.get(r) : r[c.key];
            const out = c.fmt ? c.fmt(raw, r) : raw;
            return M.h('td', { class: [c.num ? 'num' : null, c.cls ? c.cls(r) : null].filter(Boolean).join(' ') || null }, missing(out) || out === '' ? '—' : out);
          })
        );
      })
    );
    return M.h('div', { class: 'table-wrap' }, M.h('table', { class: 'data' }, thead, tbody));
  };

  /* Pills show a status with a text label, so colour is never the only signal. */
  M.pill = function pill(text, tone) {
    return M.h('span', { class: `pill ${tone || 'neutral'}` }, text == null ? '—' : M.label(text));
  };
  M.statusTone = function statusTone(s) {
    const v = String(s || '').toLowerCase();
    if (['validated', 'ok', 'pass', 'computed', 'succeeded', 'completed', 'confirmed', 'passed'].includes(v)) return 'good';
    if (['failed', 'error', 'rejected', 'degraded', 'fail'].includes(v)) return 'bad';
    if (['blocked', 'no_data', 'awaiting data', 'awaiting_data', 'warn', 'inconclusive', 'price_required', 'skipped', 'proposed', 'testing'].includes(v)) return 'warn';
    return 'neutral';
  };

  /* ---------- SVG line chart ---------- */
  const PALETTE = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)'];
  M.palette = PALETTE;

  /* series: [{name, color?, points:[{t: ms, y: number|null}]}]. Null y breaks the line. */
  M.lineChart = function lineChart(series, opts) {
    const o = opts || {};
    const W = 800;
    const Hh = o.height || 260;
    const pad = { l: 64, r: 16, t: 14, b: 30 };
    const all = series.flatMap((s) => s.points).filter((p) => p.y != null && isFinite(p.y) && isFinite(p.t));
    if (!all.length) return M.empty(o.empty || 'No plottable values in this window.');
    let tMin = Math.min(...all.map((p) => p.t));
    let tMax = Math.max(...all.map((p) => p.t));
    let yMin = Math.min(...all.map((p) => p.y));
    let yMax = Math.max(...all.map((p) => p.y));
    if (tMax === tMin) tMax = tMin + 86400000;
    if (yMax === yMin) {
      yMax += 1;
      yMin -= 1;
    }
    const span = yMax - yMin;
    yMin -= span * 0.05;
    yMax += span * 0.05;
    const x = (t) => pad.l + ((t - tMin) / (tMax - tMin)) * (W - pad.l - pad.r);
    const y = (v) => pad.t + (1 - (v - yMin) / (yMax - yMin)) * (Hh - pad.t - pad.b);
    const fmt = o.yFmt || ((v) => M.num(v, 2));

    const root = M.svg('svg', {
      viewBox: `0 0 ${W} ${Hh}`,
      role: 'img',
      'aria-label': o.label || `Line chart of ${series.map((s) => s.name).join(', ')}`,
      class: 'chart',
      preserveAspectRatio: 'none',
    });
    for (let i = 0; i <= 4; i++) {
      const v = yMin + ((yMax - yMin) * i) / 4;
      root.appendChild(M.svg('line', { x1: pad.l, x2: W - pad.r, y1: y(v), y2: y(v), class: 'grid' }));
      const tx = M.svg('text', { x: pad.l - 6, y: y(v) + 4, class: 'axis', 'text-anchor': 'end' });
      tx.textContent = fmt(v);
      root.appendChild(tx);
    }
    if (yMin < 0 && yMax > 0) {
      root.appendChild(M.svg('line', { x1: pad.l, x2: W - pad.r, y1: y(0), y2: y(0), class: 'zero' }));
    }
    [tMin, (tMin + tMax) / 2, tMax].forEach((t, i) => {
      const tx = M.svg('text', {
        x: x(t),
        y: Hh - 8,
        class: 'axis',
        'text-anchor': i === 0 ? 'start' : i === 2 ? 'end' : 'middle',
      });
      tx.textContent = new Date(t).toISOString().slice(0, 10);
      root.appendChild(tx);
    });
    series.forEach((s, idx) => {
      let d = '';
      let pen = false;
      for (const p of s.points) {
        if (p.y == null || !isFinite(p.y) || !isFinite(p.t)) {
          pen = false;
          continue;
        }
        d += `${pen ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.y).toFixed(1)} `;
        pen = true;
      }
      if (d) {
        root.appendChild(
          M.svg('path', { d: d.trim(), fill: 'none', stroke: s.color || PALETTE[idx % PALETTE.length], class: 'line' })
        );
      }
    });
    const legend = M.h(
      'ul',
      { class: 'legend' },
      series.map((s, idx) =>
        M.h(
          'li',
          null,
          M.h('span', { class: 'swatch', style: `background:${s.color || PALETTE[idx % PALETTE.length]}` }),
          s.name
        )
      )
    );
    return M.h('figure', { class: 'chart-wrap' }, root, series.length > 1 ? legend : null);
  };

  /* Horizontal bars as HTML so labels stay readable. Zero is centred when values are signed.
   * items: [{label, value, lo?, hi?, sub?}]. lo/hi draw an interval when present. */
  M.barChart = function barChart(items, opts) {
    const o = opts || {};
    const vals = items.filter((i) => !missing(i.value));
    if (!vals.length) return M.empty(o.empty || 'No values to chart.');
    const lows = vals.map((i) => (missing(i.lo) ? i.value : i.lo));
    const highs = vals.map((i) => (missing(i.hi) ? i.value : i.hi));
    let min = Math.min(0, ...lows);
    let max = Math.max(0, ...highs);
    if (max === min) max = min + 1;
    const range = max - min;
    const at = (v) => ((v - min) / range) * 100;
    const fmt = o.fmt || ((v) => M.num(v, 3));
    return M.h(
      'div',
      { class: 'bars', role: 'list', 'aria-label': o.label || 'Bar chart' },
      items.map((it) => {
        const v = it.value;
        const start = missing(v) ? 0 : Math.min(at(0), at(v));
        const width = missing(v) ? 0 : Math.abs(at(v) - at(0));
        const track = M.h(
          'div',
          { class: 'bar-track' },
          M.h('div', { class: 'bar-zero', style: `left:${at(0)}%` }),
          missing(v)
            ? null
            : M.h('div', { class: `bar-fill ${v < 0 ? 'neg' : 'pos'}`, style: `left:${start}%;width:${width}%` }),
          !missing(it.lo) && !missing(it.hi)
            ? M.h('div', {
                class: 'bar-ci',
                style: `left:${at(it.lo)}%;width:${Math.max(at(it.hi) - at(it.lo), 0.2)}%`,
                title: `interval ${fmt(it.lo)} to ${fmt(it.hi)}`,
              })
            : null
        );
        return M.h(
          'div',
          { class: 'bar-row', role: 'listitem' },
          M.h('div', { class: 'bar-label' }, it.label, it.sub ? M.h('small', null, it.sub) : null),
          track,
          M.h('div', { class: 'bar-value num' }, missing(v) ? '—' : fmt(v))
        );
      })
    );
  };

  /* ---------- rendering with stale-response protection ---------- */
  /* fill(el, fn): run fn and replace el's children. A newer fill on the same element wins. */
  M.fill = async function fill(el, fn) {
    const token = (el._fill = (el._fill || 0) + 1);
    el.replaceChildren(M.h('p', { class: 'loading', role: 'status' }, 'Loading…'));
    try {
      const out = await fn();
      if (token !== el._fill) return;
      el.replaceChildren(...[].concat(out == null ? [] : out));
    } catch (e) {
      if (token !== el._fill) return;
      el.replaceChildren(M.notice('error', 'This view could not load', e.message || String(e)));
    }
  };

  /* Run several requests; a failed request becomes an error value instead of failing the view. */
  M.settle = async function settle(map) {
    const keys = Object.keys(map);
    const results = await Promise.allSettled(keys.map((k) => map[k]));
    const out = {};
    keys.forEach((k, i) => {
      const r = results[i];
      out[k] = r.status === 'fulfilled' ? r.value : { __error: r.reason ? r.reason.message : 'request failed' };
    });
    return out;
  };
  M.failed = (v) => v && typeof v === 'object' && '__error' in v;
  M.errorNote = (v, title) => M.notice('error', title || 'Part of this view could not load', v.__error);

  /* ---------- router, nav, theme ---------- */
  M.route = function route() {
    const raw = location.hash.replace(/^#\/?/, '');
    const id = raw.split('?')[0] || 'overview';
    const sec = M.sections.find((s) => s.id === id) || M.sections[0];
    document.querySelectorAll('#nav a').forEach((a) => {
      const on = a.getAttribute('href') === `#/${sec.id}`;
      a.classList.toggle('active', on);
      if (on) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    document.title = `${sec.title} · Market Intelligence AI`;
    const main = document.getElementById('view');
    const head = M.h(
      'header',
      { class: 'view-head' },
      M.h('p', { class: 'eyebrow' }, sec.group),
      M.h('h1', null, sec.title),
      M.h('p', { class: 'blurb' }, sec.blurb),
      M.h(
        'div',
        { class: 'view-actions' },
        M.h(
          'button',
          { type: 'button', class: 'btn', onclick: () => M.route() },
          'Refresh this view'
        )
      )
    );
    const body = M.h('div', { class: 'view-body' });
    main.replaceChildren(head, body);
    main.focus({ preventScroll: true });
    Promise.resolve()
      .then(() => sec.render(body))
      .then((out) => {
        if (Array.isArray(out)) body.replaceChildren(...out);
      })
      .catch((e) => body.replaceChildren(M.notice('error', 'This view could not load', e.message)));
  };

  M.buildNav = function buildNav() {
    const nav = document.getElementById('nav');
    const groups = [];
    M.sections.forEach((s) => {
      let g = groups.find((x) => x.name === s.group);
      if (!g) {
        g = { name: s.group, items: [] };
        groups.push(g);
      }
      g.items.push(s);
    });
    nav.replaceChildren(
      ...groups.map((g) =>
        M.h(
          'div',
          { class: 'nav-group' },
          M.h('p', { class: 'nav-title' }, g.name),
          M.h(
            'ul',
            null,
            g.items.map((s) => M.h('li', null, M.h('a', { href: `#/${s.id}` }, s.title)))
          )
        )
      )
    );
  };

  M.applyTheme = function applyTheme(mode) {
    document.documentElement.setAttribute('data-theme', mode);
    const btn = document.getElementById('theme');
    if (btn) btn.textContent = mode === 'dark' ? 'Light theme' : 'Dark theme';
    try {
      localStorage.setItem('mia-theme', mode);
    } catch (e) {
      /* storage can be unavailable; the theme still applies for this page */
    }
  };

  M.initTheme = function initTheme() {
    let saved = null;
    try {
      saved = localStorage.getItem('mia-theme');
    } catch (e) {
      saved = null;
    }
    const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    M.applyTheme(saved || (prefersDark ? 'dark' : 'light'));
    document.getElementById('theme').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme');
      M.applyTheme(cur === 'dark' ? 'light' : 'dark');
    });
  };

  /* Header status: data freshness and the research-only statement, from the status endpoint. */
  M.loadHeader = async function loadHeader() {
    const el = document.getElementById('header-status');
    try {
      const s = await M.api('/api/dashboard/status');
      el.textContent = `API ${s.version} · ${s.app_env} · checked ${M.dt(s.generated_at)} · ${M.int(s.counts.economic_observations)} observations`;
      M.status = s;
    } catch (e) {
      el.textContent = `Status unavailable: ${e.message}`;
    }
  };

  /* ---------- live updates (/ws/live) ---------- */
  /* The socket carries version notices only, never data. A notice shows a banner and the user
   * chooses when to refresh, so a form in progress is not wiped. A rejected key stops retries. */
  M.live = function live() {
    const bar = document.getElementById('live-banner');
    if (!bar || !('WebSocket' in window)) return;
    const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/live`;
    let known = null;
    let delay = 1000;
    let stopped = false;

    const hide = () => {
      bar.hidden = true;
      bar.replaceChildren();
    };
    const show = (text, refresh) => {
      const kids = [M.h('span', null, text)];
      if (refresh) {
        kids.push(
          M.h(
            'button',
            {
              class: 'btn',
              type: 'button',
              onclick: () => {
                hide();
                M.loadHeader();
                M.route();
              },
            },
            'Refresh view'
          )
        );
      }
      bar.replaceChildren(...kids);
      bar.hidden = false;
    };
    window.addEventListener('hashchange', hide);

    const connect = () => {
      if (stopped) return;
      const ws = new WebSocket(url);
      ws.onopen = () => {
        const key = M.apiKey();
        if (key) ws.send(JSON.stringify({ type: 'auth', api_key: key }));
      };
      ws.onmessage = (ev) => {
        let msg = null;
        try {
          msg = JSON.parse(ev.data);
        } catch (e) {
          return;
        }
        if (!msg || (msg.type !== 'ready' && msg.type !== 'changed')) return;
        delay = 1000;
        if (known !== null && msg.version !== known) {
          show('Stored data has changed since this view was loaded.', true);
        }
        known = msg.version;
      };
      ws.onclose = (ev) => {
        if (ev.code === 1008) {
          stopped = true;
          show('Live updates are off: the API key was missing or rejected. Reload the page to enter it.', false);
          return;
        }
        setTimeout(connect, delay);
        delay = Math.min(delay * 2, 60000);
      };
    };
    connect();
  };

  window.addEventListener('hashchange', () => M.route());
  window.addEventListener('DOMContentLoaded', () => {
    M.initTheme();
    M.buildNav();
    M.loadHeader();
    M.live();
    if (!location.hash) location.hash = '#/overview';
    M.route();
  });
})();
