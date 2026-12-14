import { expect, test, type Page } from '@playwright/test'
import { join } from 'node:path'

async function screenshot(page: Page, name: string) {
  if (process.env.COMPASS_SCREENSHOTS) await page.screenshot({ path: join(process.env.COMPASS_SCREENSHOTS, `${name}.png`), fullPage: true })
}

async function expectJointApplicationEvidence(page: Page) {
  const quote = page.locator('blockquote').filter({ hasText: /joint applications are unavailable/i }).first()
  await expect(quote).toBeAttached()
  if (!await quote.isVisible()) await quote.locator('..').locator('summary').click()
  await expect(quote).toBeVisible()
}

test('shows the activated release and handles multilingual follow-ups and local voice capture', async ({ page }) => {
  await page.goto('/')
  const input = page.getByLabel(/ask about a fictional/i)
  const ask = page.getByRole('button', { name: 'Ask Compass' })
  await input.fill('What is the monthly minimum balance for Juniper Savings?')
  await ask.click()
  await expect(page.locator('.answer-claims').getByText('Monthly minimum balance is INR 10000.', { exact: true })).toBeVisible()
  if (!await page.getByText(/source checked/i).first().isVisible()) await page.locator('.evidence summary').first().click()
  await expect(page.getByText(/source checked/i).first()).toBeVisible()
  await screenshot(page, 'customer-updated-policy')
  await input.fill('What is the eligibility for Alder Savings?')
  await ask.click()
  await expectJointApplicationEvidence(page)
  await input.fill('Can I apply jointly?')
  await ask.click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expectJointApplicationEvidence(page)
  await page.getByLabel('Language').selectOption('hi')
  await page.getByLabel('किसी काल्पनिक बैंकिंग उत्पाद के बारे में पूछें').fill('Alder Savings संयुक्त आवेदन')
  await page.getByRole('button', { name: 'कम्पास से पूछें' }).click()
  await expect(page.getByRole('heading', { name: 'उत्तर' })).toBeVisible()
  await expectJointApplicationEvidence(page)
  await screenshot(page, 'customer-hindi-interface')
  await page.getByLabel('Language').selectOption('en')
  await page.getByRole('button', { name: 'Start recording' }).click()
  await expect(page.getByText(/recording\. you can stop/i)).toBeVisible()
  // Let the synthetic device produce at least one 250 ms recorder chunk.
  await page.waitForTimeout(600)
  await page.getByRole('button', { name: 'Stop recording' }).click()
  await expect(page.getByRole('button', { name: 'Request transcription' })).toBeVisible()
  await page.getByRole('button', { name: 'Request transcription' }).click()
  await expect(page.getByText(/transcription is unavailable/i)).toBeVisible()
})

test('admin shows actual reviews and queues an authenticated refresh', async ({ page }) => {
  const token = process.env.COMPASS_ADMIN_TOKEN
  if (!token) throw new Error('Isolated administrator token required')
  await page.goto('/?admin=1')
  await page.getByLabel('Administrator token').fill(token)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Active knowledge release' })).toBeVisible()
  await expect(page.getByText('updated · active', { exact: true })).toBeVisible()
  await expect(page.getByText('invalid · quarantined', { exact: true })).toBeVisible()
  await page.getByLabel('Synthetic scenario').selectOption('updated')
  const refresh = page.waitForResponse(reply => reply.url().endsWith('/api/v1/admin/refresh'))
  await page.getByRole('button', { name: 'Queue refresh' }).click()
  const queued = await refresh
  expect(queued.status()).toBe(202)
  const { job_id: jobId } = await queued.json()
  await expect.poll(async () => {
    const response = await page.request.get('/api/v1/admin/status', { headers: { Authorization: `Bearer ${token}` } })
    const data = await response.json()
    return data.jobs.find((job: { id: string }) => job.id === jobId)?.state
  }).toBe('complete')
  await expect(page.getByText(/updated · complete · 0 changes/).first()).toBeVisible({ timeout: 15_000 })
  await screenshot(page, 'admin-operations')
})

test('cross-origin host widget queries the API and keeps host controls usable', async ({ page }) => {
  const host = process.env.COMPASS_WIDGET_HOST ?? 'http://127.0.0.1:55179/demo.html'
  await page.goto(host)
  await page.getByText('Host page interaction').click()
  await expect(page.getByText('The host page remains usable when the widget opens.')).toBeVisible()
  await page.getByRole('button', { name: 'Open AU Compass' }).press('Enter')
  const frame = page.frameLocator('iframe[title="AU Compass conversational widget"]')
  await frame.getByLabel(/ask about a fictional/i).fill('What is the monthly minimum balance for Juniper Savings?')
  await frame.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(frame.locator('.answer-claims').getByText('Monthly minimum balance is INR 10000.', { exact: true })).toBeVisible()
  await expect(frame.getByRole('heading', { name: 'Answer', exact: true })).toBeInViewport()
  await screenshot(page, 'cross-origin-widget')
  await page.getByRole('button', { name: 'Close AU Compass' }).click()
  await expect(page.locator('iframe[title="AU Compass conversational widget"]')).toBeHidden()
  await page.setViewportSize({ width: 375, height: 700 })
  await page.getByRole('button', { name: 'Open AU Compass' }).press('Enter')
  await expect(page.locator('iframe[title="AU Compass conversational widget"]')).toBeInViewport({ ratio: 1 })
  await frame.getByLabel(/ask about a fictional/i).press('Escape')
  await expect(page.locator('iframe[title="AU Compass conversational widget"]')).toBeHidden()
  await expect(page.getByRole('button', { name: 'Open AU Compass' })).toBeFocused()
  await page.getByRole('button', { name: 'Open AU Compass' }).press('Enter')
  await frame.getByRole('button', { name: 'Close banking assistant' }).press('Enter')
  await expect(page.locator('iframe[title="AU Compass conversational widget"]')).toBeHidden()
  await expect(page.getByRole('button', { name: 'Open AU Compass' })).toBeFocused()
  const refused = new URL(host)
  refused.hostname = 'localhost'
  await page.goto(refused.href)
  const blocked = page.waitForEvent('console', { predicate: message => message.text().includes('frame-ancestors') })
  await page.getByRole('button', { name: 'Open AU Compass' }).click()
  await blocked
  await expect(page.getByText(/Example host site/)).toBeVisible()
})
