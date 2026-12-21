import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import react from '@vitejs/plugin-react';
import type { Plugin } from 'vite';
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

// The equation editor's fonts (MathLive's, from node_modules) are served by the app itself at /mathlive/fonts/<name>:
// in development from the package's folder, in the build as files of the app. Nothing is fetched from another site.
const FONTS = join(import.meta.dirname, 'node_modules', 'mathlive', 'fonts');

function mathliveFonts(): Plugin {
  const names = (): string[] => (existsSync(FONTS) ? readdirSync(FONTS).filter((name) => !name.startsWith('.')) : []);
  return {
    name: 'litwik-mathlive-fonts',
    configureServer(server) {
      const known = new Set(names()); // the fonts there when the server starts: any other name is not served
      server.middlewares.use('/mathlive/fonts', (req, res) => {
        const name = (req.url ?? '').split('?')[0]?.replace(/^\//, '') ?? ''; // (font names need no decoding)
        if (!known.has(name)) {
          res.statusCode = 404;
          res.end();
          return;
        }
        res.setHeader('Content-Type', name.endsWith('.woff2') ? 'font/woff2' : 'application/octet-stream');
        res.end(readFileSync(join(FONTS, name)));
      });
    },
    generateBundle() {
      const found = names();
      if (!found.some((name) => name.endsWith('.woff2'))) this.error('mathlive fonts not found');
      for (const name of found) this.emitFile({ type: 'asset', fileName: `mathlive/fonts/${name}`, source: readFileSync(join(FONTS, name)) });
    },
  };
}

export default defineConfig({
  plugins: [react(), mathliveFonts()],
  server: { host: '127.0.0.1', port: 5173, proxy: { '/api': { target: service, changeOrigin: false } } },
  // The built app goes into the Python package, so that the wheel (and a downloaded litwik) carries it: install.py
  // serves it from there. The folder holds nothing else, so it is emptied before each build.
  build: { outDir: '../src/litwik/web', emptyOutDir: true, sourcemap: false },
  test: { environment: 'jsdom', globals: false },
});
