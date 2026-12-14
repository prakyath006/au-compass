import { expect, test } from '@playwright/test'

test('shows G1 table evidence and abstains on an unsupported opening fee through the real API', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText(/synthetic fixture mode/i)).toBeVisible()
  const question = page.getByLabel(/ask about a fictional/i)
  await question.fill('What is the rural monthly balance for Cedar Current?')
  const response = page.waitForResponse(reply => reply.url().endsWith('/api/v1/query'))
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  const result = await (await response).json()
  expect(result.knowledge_release).toMatch(/^local-/)
  await expect(page.getByRole('heading', { name: 'Source evidence' })).toBeVisible()
  await expect(page.getByRole('blockquote')).toContainText('Branch category: Rural')
  await expect(page.getByRole('blockquote')).toContainText('INR 1,800')
  await question.fill('What is the opening fee for Cedar Current?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Insufficient evidence' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Source evidence' })).toHaveCount(0)
})
