import { expect, test } from '@playwright/test'

test('resolves all previously failed natural-language, Hinglish, and multi-turn queries in live browser', async ({ page }) => {
  await page.goto('/')

  // c1: comparison starter -> c3: multi-product follow-up & difference calculation
  const input = page.getByLabel(/ask about a fictional banking product/i)
  await input.fill('Compare Juniper Savings and Maple Savings.')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  const table = page.getByRole('table', { name: 'Product comparison' })
  await expect(table).toBeVisible()

  await input.fill('Which account requires less money to be maintained, and by how much?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.locator('.answer-card')).toContainText(/Maple Savings.*1200.*1300/i)
  await expect(page.getByRole('table', { name: 'Product comparison' })).toBeVisible()

  // New session: single-product follow-ups (c8b balance follow-up)
  await page.getByRole('button', { name: 'Start a new conversation' }).click()
  await input.fill('What is the monthly minimum balance for Maple Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.locator('.answer-card')).toContainText('INR 1200')

  await input.fill('What is its minimum balance?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.locator('.answer-card')).toContainText('INR 1200')

  // c2: short product alias + balance paraphrase
  await page.getByRole('button', { name: 'Start a new conversation' }).click()
  await input.fill('How much money must I keep in my Maple account each month?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.locator('.answer-card')).toContainText('INR 1200')

  // c4: threshold discovery separated from full eligibility
  await page.getByRole('button', { name: 'Start a new conversation' }).click()
  await input.fill("I have Rs. 1500. Which account's minimum balance requirement can I satisfy?")
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.locator('.answer-card')).toContainText(/Maple Savings.*1200/i)

  // c6: Hinglish short-name comparison
  await page.getByRole('button', { name: 'Start a new conversation' }).click()
  await input.fill('Juniper aur Maple mein minimum balance kiska kam hai?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Jawaab', exact: true })).toBeVisible()
  await expect(page.locator('.answer-card')).toContainText(/Maple Savings.*1200/i)

  // c7: greeting handles naturally without Insufficient evidence
  await page.getByRole('button', { name: 'Start a new conversation' }).click()
  await input.fill('hello')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.locator('.answer-card')).toContainText(/compare indexed banking products/i)
})
