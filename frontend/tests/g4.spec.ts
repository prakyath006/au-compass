import { expect, test } from '@playwright/test'

test('release UI serves persisted citations and limits monitoring to read-only operations', async ({ page }) => {
  const token = process.env.COMPASS_MONITOR_TOKEN
  if (!token) throw new Error('Configure the disposable monitor credential')
  const response = await page.goto('/')
  expect(response?.headers()['content-security-policy']).toContain("frame-ancestors 'self'")
  await page.getByLabel(/ask about a fictional banking product/i).fill('What is the monthly minimum balance for Maple Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.locator('.answer-claims p').first()).toContainText('Monthly minimum balance is INR 1200.')
  await expect(page.locator('.answer-claims')).not.toContainText('Applicants must be at least 21 years old')
  const quote = page.locator('blockquote').filter({ hasText: 'Monthly minimum balance is INR 1200.' }).first()
  if (!await quote.isVisible()) await quote.locator('..').locator('summary').click()
  await expect(quote).toBeVisible()
  await page.getByLabel(/ask about a fictional banking product/i).fill('What about its monthly fee?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.locator('.answer-claims')).toContainText('Salary customers are exempt.')

  await page.goto('/?admin=1')
  await page.getByLabel('Administrator token').fill(token)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Active knowledge release' })).toBeVisible()
  await expect(page.getByText(/worker last polled/i)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Queue refresh' })).toHaveCount(0)
  const denied = await page.request.post('/api/v1/admin/refresh', {
    headers: { Authorization: `Bearer ${token}` }, data: { scenario: 'original' },
  })
  expect(denied.status()).toBe(403)
})
