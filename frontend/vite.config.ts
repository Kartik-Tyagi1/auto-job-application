import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The dashboard talks to the Python API (uv run jobapp serve) on port 8000.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
