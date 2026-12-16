import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  testMatch: process.env.COMPASS_BROWSER_PROFILE === 'g4' ? ['**/g4.spec.ts', '**/ui-refinement.spec.ts', '**/final-integration.spec.ts', '**/conversational.spec.ts']
    : process.env.COMPASS_BROWSER_PROFILE === 'g3' ? '**/g3.spec.ts'
    : process.env.COMPASS_BROWSER_PROFILE === 'g2' ? '**/g2.spec.ts'
    : process.env.COMPASS_BROWSER_PROFILE === 'g1' ? '**/g1.spec.ts' : '**/query.spec.ts',
  use: {
    baseURL: process.env.COMPASS_WEB_URL ?? 'http://127.0.0.1:5173',
    channel: process.env.COMPASS_BROWSER_CHANNEL || undefined,
    trace: 'retain-on-failure',
    launchOptions: process.env.COMPASS_BROWSER_PROFILE === 'g3' ? {
      args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
    } : undefined,
  },
})
