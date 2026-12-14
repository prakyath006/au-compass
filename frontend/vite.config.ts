import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const backend = process.env.COMPASS_BACKEND_ORIGIN ?? 'http://127.0.0.1:8000'
const proxy = { '/api': backend }
const frameOrigins = (process.env.COMPASS_WIDGET_HOSTS ?? '').split(',').map(value => value.trim())
  .filter(value => /^https:\/\/[a-z0-9.-]+(?::\d{1,5})?$/i.test(value) || /^http:\/\/(?:localhost|127\.0\.0\.1):\d{1,5}$/.test(value))
const headers = { 'Content-Security-Policy': `frame-ancestors 'self' ${frameOrigins.join(' ')}`.trim() }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy, headers },
  preview: { proxy, headers },
})
