import path from "path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"
import { inspectAttr } from 'kimi-plugin-inspect-react'
import vercel from './vercel.json'

// `vite preview` serves the production build with the same security headers Vercel sends,
// so the Content-Security-Policy can be tested locally before deploying.
const productionHeaders = Object.fromEntries(
  vercel.headers[0].headers
    .filter((h) => h.key !== 'Strict-Transport-Security') // preview runs on plain http
    .map((h) => [h.key, h.value]),
)

// https://vite.dev/config/
export default defineConfig({
  base: './',
  plugins: [inspectAttr(), react()],
  server: {
    port: 3000,
    host: true,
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
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
