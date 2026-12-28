import path from "path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"
import { inspectAttr } from 'kimi-plugin-inspect-react'
import vercel from './vercel.json'
import { previewRoutesPlugin, seoPlugin, siteUrlPlugin } from './scripts/seoPlugin'

// `vite preview` serves the production build with the same security headers Vercel sends,
// so the Content-Security-Policy can be tested locally before deploying.
const productionHeaders = Object.fromEntries(
  vercel.headers[0].headers
    .filter((h) => h.key !== 'Strict-Transport-Security') // preview runs on plain http
    .map((h) => [h.key, h.value]),
)

// https://vite.dev/config/
// The inspector stamps code-path="src/..." on every element. It's for local debugging only,
// so production builds leave it out.
export default defineConfig(({ command }) => ({
  // Absolute asset URLs: pages live at real paths now (/negotiations/123), not under one hash route.
  base: '/',
  plugins: [command === 'serve' && inspectAttr(), react(), siteUrlPlugin(), seoPlugin(), previewRoutesPlugin()],
  server: {
    port: 3000,
    host: true,
    watch: { ignored: ['**/desktop/**'] }, // the desktop app's builds hold thousands of files
    // Only nosniff here: the full CSP from vercel.json would block Vite's hot-reload scripts.
    headers: { 'X-Content-Type-Options': 'nosniff' },
    // Same-origin API calls: the browser talks to :3000 and Vite forwards
    // /api to the FastAPI backend, so the session cookie just works.
    proxy: {
      '/api': { target: process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  preview: {
    headers: productionHeaders,
    proxy: {
      '/api': { target: process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  build: {
    rollupOptions: {
      output: {
        // Libraries change far less often than the app, so browsers keep them cached between deploys.
        manualChunks: (id) => {
          if (/node_modules\/(react|react-dom|react-router|scheduler)\//.test(id)) return 'react-vendor'
          if (/node_modules\/(framer-motion|motion-dom|motion-utils)\//.test(id)) return 'motion-vendor'
          return undefined
        },
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
}));
