import { useEffect, useState } from 'react';
import { errorText } from './api';

export type Load<T> = { status: 'loading' } | { status: 'ready'; data: T } | { status: 'error'; error: string };

/* Runs fn when deps change. A response for an older request is ignored (stale-response protection). */
export function useLoad<T>(fn: () => Promise<T>, deps: readonly unknown[]): Load<T> {
  const [state, setState] = useState<Load<T>>({ status: 'loading' });
  useEffect(() => {
    let current = true;
    setState({ status: 'loading' });
    fn().then(
      (data) => current && setState({ status: 'ready', data }),
      (e) => current && setState({ status: 'error', error: errorText(e) })
    );
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}
