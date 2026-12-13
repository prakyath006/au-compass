import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const backend = process.env.COMPASS_BACKEND_ORIGIN ?? 'http://127.0.0.1:8000'
const proxy = { '/api': backend }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy },
  preview: { proxy },
})
