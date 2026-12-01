import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// In development the app runs on Vite's port and /api is passed to the litwik service
// (start it with `litwik service`, or set LITWIK_SERVICE to another address).
// The service answers its owner only, by the token it gives the browser as a cookie (`litwik open`). Cookies are kept
// per computer name, not per port, so a browser opened once with `litwik open` sends that cookie to Vite's port too,
// and the proxy passes it on as it is. The proxy does not add the token itself: anyone else logged in to the same
// computer can reach port 5173, and a proxy that signed their requests with the owner's token would hand them the
// service. In a browser that has no cookie yet the app says to open litwik with `litwik open`. The same holds the
// other way: the browser sends the cookie to whatever serves 127.0.0.1:5173, so on a computer others log in to run
// this on your own computer, with LITWIK_SERVICE set to your end of an SSH tunnel (docs/app.md, SECURITY.md).
const service = process.env.LITWIK_SERVICE ?? 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', port: 5173, proxy: { '/api': { target: service, changeOrigin: false } } },
  // The built app goes into the Python package, so that the wheel (and a downloaded litwik) carries it: install.py
  // serves it from there. The folder holds nothing else, so it is emptied before each build.
  build: { outDir: '../src/litwik/web', emptyOutDir: true, sourcemap: false },
  test: { environment: 'jsdom', globals: false },
});
