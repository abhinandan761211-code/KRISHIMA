import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev: the Vite proxy forwards /api/* (and /health) to the FastAPI backend, so the
// browser only ever talks to one origin and no CORS setup is needed.
// Prod: see README "Production API routing" — serve the built assets behind a
// reverse proxy that maps /api to the FastAPI service.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_PROXY_TARGET ?? 'http://localhost:8000',
        changeOrigin: true,
      },
      '/health': {
        target: process.env.VITE_PROXY_TARGET ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
