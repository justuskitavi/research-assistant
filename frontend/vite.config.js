import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // API_URL and API_TOKEN live in frontend/.env.local. They are read here, on the dev
  // server only, and are never sent to the browser.
  const env = loadEnv(mode, process.cwd(), '')
  const live = Boolean(env.API_URL)

  return {
    plugins: [react()],
    // Tells the app whether to call the real backend or use the built-in sample papers.
    define: { 'import.meta.env.VITE_LIVE_API': JSON.stringify(live) },
    server: {
      // The browser talks to /api on the dev server; the dev server forwards to the real
      // backend and adds the token. This also avoids CORS, which the backend doesn't enable.
      proxy: live
        ? {
            '/api': {
              target: env.API_URL,
              changeOrigin: true,
              rewrite: (path) => path.replace(/^\/api/, ''),
              headers: env.API_TOKEN ? { Authorization: `Bearer ${env.API_TOKEN}` } : {},
            },
          }
        : undefined,
    },
  }
})