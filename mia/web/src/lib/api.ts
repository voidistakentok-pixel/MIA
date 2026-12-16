/* API client. The optional key lives in sessionStorage for this tab only. */
const KEY_STORE = 'mia_api_key';
export const AUTH_EVENT = 'mia:auth-required';

/* Origin of the API (the gateway). Empty means same origin, as in the single-server layout.
 * Set VITE_API_BASE at build time when the dashboard is hosted elsewhere, e.g. https://api.example.com */
const API_BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/$/, '');

/* WebSocket URL for an API path, on the same host as the API. */
export function wsUrl(path: string): string {
  const base = API_BASE || location.origin;
  const url = new URL(path, base);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}

export function apiKey(): string {
  try {
    return sessionStorage.getItem(KEY_STORE) || '';
  } catch {
    return '';
  }
}

export function saveApiKey(value: string): void {
  try {
    sessionStorage.setItem(KEY_STORE, value);
  } catch {
    /* storage unavailable: the reload after this will ask again */
  }
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(params)) {
    if (v === null || v === undefined || v === '') continue;
    parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  }
  return parts.length ? `?${parts.join('&')}` : '';
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const key = apiKey();
  if (key) headers['X-API-Key'] = key;
  const init: RequestInit = { method, headers };
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const res = await fetch(API_BASE + path, init);
  if (res.status === 401) window.dispatchEvent(new Event(AUTH_EVENT));
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && data.detail;
    let msg = `HTTP ${res.status}`;
    if (typeof detail === 'string') msg = detail;
    else if (Array.isArray(detail)) msg = detail.map((d) => d.msg).join('; ');
    throw new ApiError(msg, res.status);
  }
  return data as T;
}

export const api = <T = any>(path: string): Promise<T> => request<T>('GET', path);
export const apiPost = <T = any>(path: string, body: unknown): Promise<T> => request<T>('POST', path, body);

export function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/* Several requests. A failed one becomes a Failed value instead of failing the whole view. */
export type Failed = { __error: string };
export const failed = (v: unknown): v is Failed => !!v && typeof v === 'object' && '__error' in (v as object);

export async function settle<T extends Record<string, Promise<any>>>(
  map: T
): Promise<{ [K in keyof T]: Awaited<T[K]> | Failed }> {
  const keys = Object.keys(map) as (keyof T)[];
  const results = await Promise.allSettled(keys.map((k) => map[k]));
  const out: any = {};
  keys.forEach((k, i) => {
    const r = results[i];
    out[k] = r.status === 'fulfilled' ? r.value : { __error: r.reason ? errorText(r.reason) : 'request failed' };
  });
  return out;
}
