import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// In development the app runs on Vite's port and /api is passed to the litwik service
// (start it with `litwik service`, or set LITWIK_SERVICE to another address).
const service = process.env.LITWIK_SERVICE ?? 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', port: 5173, proxy: { '/api': { target: service, changeOrigin: false } } },
  // The built app goes into the Python package, so that the wheel (and a downloaded litwik) carries it: install.py
  // serves it from there. The folder holds nothing else, so it is emptied before each build.
  build: { outDir: '../src/litwik/web', emptyOutDir: true, sourcemap: false },
  test: { environment: 'jsdom', globals: false },
});
