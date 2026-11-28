import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // The API (FastAPI, backend/) runs on 8000; the page calls it as /api/...
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
