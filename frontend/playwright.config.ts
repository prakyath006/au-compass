import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  use: {
    baseURL: process.env.COMPASS_WEB_URL ?? 'http://127.0.0.1:5173',
    channel: process.env.COMPASS_BROWSER_CHANNEL || undefined,
    trace: 'retain-on-failure',
  },
})
