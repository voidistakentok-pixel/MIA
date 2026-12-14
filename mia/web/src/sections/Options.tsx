import { api } from '../lib/api';
import { type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, GapNotices, Async } from '../components/ui';

export default function Options() {
  const load = useLoad(() => api<Row>('/api/dashboard/status'), []);
  return (
    <Async load={load}>
      {(st) => (
        <>
          <Card title="Options data">
            <GapNotices
              status={st}
              pattern={/Option/}
              fallbackTitle="Options chain"
              fallbackBody="No options data is stored. Volatility is shown through the VIX series in Cross-Asset Relations and Macro."
            />
          </Card>
          <Card title="Volatility proxy in use">
            <Sub>The VIX close (FRED.VIXCLS) is the only volatility series stored. It is a market-implied S&P 500 measure, not an options-chain analysis.</Sub>
          </Card>
        </>
      )}
    </Async>
  );
}
