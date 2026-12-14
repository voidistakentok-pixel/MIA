import { defineConfig } from 'vite';

// The API serves the built dashboard at /app/ (mia/api/app.py). Dev runs on :5173 and proxies to the API on :8000.
const API = process.env.MIA_API_URL ?? 'http://127.0.0.1:8000';

export default defineConfig({
  base: '/app/',
  build: { outDir: 'dist', emptyOutDir: true, sourcemap: false },
  oxc: { jsx: { runtime: 'automatic' } },
  server: {
    port: 5173,
    proxy: {
      '/api': API,
      '/health': API,
      '/ws': { target: API.replace(/^http/, 'ws'), ws: true },
    },
  },
});
