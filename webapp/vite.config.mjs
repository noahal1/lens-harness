import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'

// Build each page as its own entry so lens_harness.serve can keep serving
// static files from webapp/dist with the same route layout as before.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: 'dist',
    rollupOptions: {
      input: {
        docs: resolve(__dirname, 'docs.html'),
        studio: resolve(__dirname, 'studio.html'),
      },
    },
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
