import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// In development the app runs on Vite's port and /api is passed to the litwik service
// (start it with `litwik service`, or set LITWIK_SERVICE to another address).
const service = process.env.LITWIK_SERVICE ?? 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', port: 5173, proxy: { '/api': { target: service, changeOrigin: false } } },
  build: { outDir: 'dist', sourcemap: false },
  test: { environment: 'jsdom', globals: false },
});
