import { useEffect, useRef, useState, type ComponentType, type FormEvent } from 'react';
import { api, apiKey, saveApiKey, AUTH_EVENT } from './lib/api';
import { int, dt, type Row } from './lib/format';
import { useLoad } from './lib/useLoad';
import { initialTheme, storeTheme, type Theme } from './lib/theme';
import Overview from './sections/Overview';
import Explorer from './sections/Explorer';
import Macro from './sections/Macro';
import CrossAsset from './sections/CrossAsset';
import Futures from './sections/Futures';
import Options from './sections/Options';
import Companies from './sections/Companies';
import Events from './sections/Events';
import Geopolitics from './sections/Geopolitics';
import News from './sections/News';
import Research from './sections/Research';
import Anomalies from './sections/Anomalies';
import Patterns from './sections/Patterns';
import Regimes from './sections/Regimes';
import Forecasts from './sections/Forecasts';
import Stocks from './sections/Stocks';
import StrategyLab from './sections/StrategyLab';
import PaperTrading from './sections/PaperTrading';
import ForecastAccuracy from './sections/ForecastAccuracy';
import Agents from './sections/Agents';
import Reports from './sections/Reports';
import DataQuality from './sections/DataQuality';
import Settings from './sections/Settings';

type Section = { id: string; group: string; title: string; blurb: string; View: ComponentType };

/* Section order here is the nav order. Groups appear in the order their first section does. */
const SECTIONS: Section[] = [
  { id: 'overview', group: 'Overview', title: 'Global Overview', blurb: 'Data freshness, validated findings, blocked areas and attention items. Every figure is read from the API when the view opens.', View: Overview },
  { id: 'explorer', group: 'Market data', title: 'Data Explorer', blurb: 'Search stored economic series and read them as they were known on a chosen date. Listings are looked up in the instrument master.', View: Explorer },
  { id: 'macro', group: 'Market data', title: 'Macro Overview', blurb: 'Latest known macro readings, the Treasury yield curve and revision history. Days behind is measured to the as-of date.', View: Macro },
  { id: 'cross-asset', group: 'Relations', title: 'Cross-Asset Relations', blurb: 'Pair relationships from the latest research run. Blocked pairs state what data is missing.', View: CrossAsset },
  { id: 'futures', group: 'Markets', title: 'Futures Positioning', blurb: 'CFTC Traders in Financial Futures positioning series. Futures prices are not stored, so only positioning is shown.', View: Futures },
  { id: 'options', group: 'Markets', title: 'Options', blurb: 'Options data status. No options chain is stored in this release.', View: Options },
  { id: 'companies', group: 'Fundamentals', title: 'Company Fundamentals', blurb: 'SEC filings by CIK. The API returns CIK identifiers and their stored series; it does not return company names.', View: Companies },
  { id: 'events', group: 'Events', title: 'Event Calendar', blurb: 'Stored events with their status and time precision, and an event study on any stored series. Estimated events are excluded unless asked for.', View: Events },
  { id: 'geopolitics', group: 'Events', title: 'Geopolitical Risk', blurb: 'Geopolitical event records. Shows only what is stored; no geopolitical feed is connected.', View: Geopolitics },
  { id: 'news', group: 'Events', title: 'News Intelligence', blurb: 'News is not ingested. This page lists sources and their status so the gap is explicit.', View: News },
  { id: 'research', group: 'Research', title: 'Research Runs', blurb: 'Deterministic research runs: the panel used, the pairs tested and the coverage of each run.', View: Research },
  { id: 'anomalies', group: 'Monitoring', title: 'Anomalies and Staleness', blurb: 'Robust z-scores of the latest transformed value for each panel series, and how many days each series is behind the panel end.', View: Anomalies },
  { id: 'patterns', group: 'Research', title: 'Hypotheses', blurb: 'Autonomous hypotheses from the latest run, each with its pair, lag and status. Validated means the pair passed the controlled holdout test. It is a research finding, not a trading signal.', View: Patterns },
  { id: 'regimes', group: 'Research', title: 'Market Regimes', blurb: 'Regime labels from the latest research run, one per model per day, with the model probability of the assigned label. Labels describe the state of the stored data; they are not forecasts.', View: Regimes },
  { id: 'stocks', group: 'Markets', title: 'Stock Chart and Forecast', blurb: 'Live five-minute candles with volume and the latest quote, and daily adjusted candles with a statistical price forecast for each stored equity. The forecast shows its own holdout evidence.', View: Stocks },
  { id: 'strategy', group: 'Strategy', title: 'Strategy Lab', blurb: 'Test a simple rule on one stored equity with daily adjusted bars, fills at the next open and a cost per trade. Settings are chosen on the earlier period only; the holdout is reported separately and compared with buy and hold.', View: StrategyLab },
  { id: 'paper', group: 'Strategy', title: 'Paper Trading', blurb: 'Simulated accounts with a kill switch, position and drawdown limits, and a full order and audit trail. Fills use stored closing prices. Nothing is sent to a broker.', View: PaperTrading },
  { id: 'forecasts', group: 'Forecasting', title: 'Forecasts', blurb: 'Forecast models from the latest run, by target. The chart compares holdout predictions with realised values. Models that failed their gates are listed with the reasons.', View: Forecasts },
  { id: 'forecast-accuracy', group: 'Forecasting', title: 'Forecast Accuracy', blurb: 'Holdout scores for each model against its target benchmark. Skill is 1 minus the model MSE divided by the benchmark MSE, so above zero means lower error than the benchmark. The Diebold-Mariano p-value tests whether that difference is distinguishable from noise; q is adjusted for multiple testing.', View: ForecastAccuracy },
  { id: 'agents', group: 'Agents', title: 'Agent Desk', blurb: 'Ask a question. Agents answer only from stored, dated evidence and list what they could not establish. Each question is saved as a run with its report.', View: Agents },
  { id: 'reports', group: 'Agents', title: 'Reports', blurb: 'Stored reports from agent questions and runs. Each shows the answer it was given.', View: Reports },
  { id: 'data-quality', group: 'System', title: 'Data Quality', blurb: 'Quality checks, the issues they raised and recent ingestion runs. Counts are as stored; nothing here is corrected.', View: DataQuality },
  { id: 'settings', group: 'System', title: 'Settings', blurb: 'Configuration in use. Credentials appear only as present or absent; values are never shown.', View: Settings },
];

const GROUPS = SECTIONS.reduce<string[]>((acc, s) => (acc.includes(s.group) ? acc : [...acc, s.group]), []);

/* The section id from the hash (#/id?query). Unknown ids fall back to the first section. */
function sectionFromHash(hash: string): Section {
  const id = hash.replace(/^#\/?/, '').split('?')[0] || 'overview';
  return SECTIONS.find((s) => s.id === id) ?? SECTIONS[0];
}

/* Live updates (/ws/live). The socket carries version notices only, never data. The banner
 * lets the user choose when to refresh, so a form in progress is not wiped. A rejected key stops retries. */
type Banner = { text: string; refresh: boolean } | null;

function useLive(setBanner: (b: Banner) => void) {
  useEffect(() => {
    if (!('WebSocket' in window)) return;
    const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/live`;
    let known: string | null = null;
    let delay = 1000;
    let stopped = false;
    let ws: WebSocket | null = null;
    let timer: number | undefined;

    const connect = () => {
      if (stopped) return;
      ws = new WebSocket(url);
      ws.onopen = () => {
        const key = apiKey();
        if (key) ws?.send(JSON.stringify({ type: 'auth', api_key: key }));
      };
      ws.onmessage = (ev) => {
        let msg: Row | null = null;
        try {
          msg = JSON.parse(ev.data);
        } catch {
          return;
        }
        if (!msg || (msg.type !== 'ready' && msg.type !== 'changed')) return;
        delay = 1000;
        if (known !== null && msg.version !== known) {
          setBanner({ text: 'Stored data has changed since this view was loaded.', refresh: true });
        }
        known = msg.version;
      };
      ws.onclose = (ev) => {
        if (ev.code === 1008) {
          stopped = true;
          setBanner({ text: 'Live updates are off: the API key was missing or rejected. Reload the page to enter it.', refresh: false });
          return;
        }
        if (stopped) return;
        timer = window.setTimeout(connect, delay);
        delay = Math.min(delay * 2, 60000);
      };
    };
    connect();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      ws?.close();
    };
  }, [setBanner]);
}

export default function App() {
  const [hash, setHash] = useState(location.hash);
  const [refresh, setRefresh] = useState(0);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [banner, setBanner] = useState<Banner>(null);
  const [askKey, setAskKey] = useState(false);
  const viewRef = useRef<HTMLElement>(null);

  const sec = sectionFromHash(hash);
  const status = useLoad(() => api<Row>('/api/dashboard/status'), [refresh]);

  useEffect(() => {
    if (!location.hash) location.hash = '#/overview';
    const onHash = () => {
      setHash(location.hash);
      setBanner(null);
    };
    const onAuth = () => setAskKey(true);
    window.addEventListener('hashchange', onHash);
    window.addEventListener(AUTH_EVENT, onAuth);
    return () => {
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener(AUTH_EVENT, onAuth);
    };
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    storeTheme(theme);
  }, [theme]);

  useEffect(() => {
    document.title = `${sec.title} · Market Intelligence AI`;
    viewRef.current?.focus({ preventScroll: true });
  }, [sec.id, refresh]);

  useLive(setBanner);

  const refreshView = () => {
    setBanner(null);
    setRefresh((n) => n + 1);
  };

  const View = sec.View;
  const header =
    status.status === 'ready'
      ? `API ${status.data.version} · ${status.data.app_env} · checked ${dt(status.data.generated_at)} · ${int(status.data.counts.economic_observations)} observations`
      : status.status === 'error'
        ? `Status unavailable: ${status.error}`
        : 'Checking status…';

  return (
    <>
      <a className="skip" href="#view">
        Skip to content
      </a>
      <header className="topbar">
        <div className="brand">
          <strong>Market Intelligence AI</strong>
          <span className="status" role="status">
            {header}
          </span>
        </div>
        <div className="topbar-right">
          <p className="scope">Research only. No trade execution or advice. Crypto excluded.</p>
          {askKey ? <KeyForm /> : null}
          <button type="button" className="btn" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
            {theme === 'dark' ? 'Light theme' : 'Dark theme'}
          </button>
        </div>
      </header>
      <div className="live-banner" role="status" hidden={!banner}>
        {banner ? (
          <>
            <span>{banner.text}</span>
            {banner.refresh ? (
              <button className="btn" type="button" onClick={refreshView}>
                Refresh view
              </button>
            ) : null}
          </>
        ) : null}
      </div>
      <div className="layout">
        <nav className="nav" aria-label="Sections">
          {GROUPS.map((g) => (
            <div className="nav-group" key={g}>
              <p className="nav-title">{g}</p>
              <ul>
                {SECTIONS.filter((s) => s.group === g).map((s) => {
                  const active = s.id === sec.id;
                  return (
                    <li key={s.id}>
                      <a href={`#/${s.id}`} className={active ? 'active' : undefined} aria-current={active ? 'page' : undefined}>
                        {s.title}
                      </a>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>
        <main id="view" className="main" tabIndex={-1} ref={viewRef}>
          <header className="view-head">
            <p className="eyebrow">{sec.group}</p>
            <h1>{sec.title}</h1>
            <p className="blurb">{sec.blurb}</p>
            <div className="view-actions">
              <button type="button" className="btn" onClick={refreshView}>
                Refresh this view
              </button>
            </div>
          </header>
          <div className="view-body" key={`${sec.id}:${refresh}`}>
            <View />
          </div>
        </main>
      </div>
    </>
  );
}

/* Shown when the API answers 401. The key is kept in sessionStorage for this tab only. */
function KeyForm() {
  const [value, setValue] = useState('');
  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    saveApiKey(value.trim());
    window.location.reload();
  };
  return (
    <form className="key-form" onSubmit={submit}>
      <span className="muted">This deployment requires an API key.</span>
      <input type="password" name="api-key" autoComplete="off" required aria-label="API key" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
      <button className="btn" type="submit">
        Use key
      </button>
    </form>
  );
}
