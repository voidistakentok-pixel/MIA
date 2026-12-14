// The basic Plotly build ships no types. It has the same API as the full build, so reuse the full build's types.
declare module 'plotly.js-basic-dist-min' {
  import type PlotlyNs from 'plotly.js-dist-min';
  const Plotly: typeof PlotlyNs;
  export default Plotly;
}
