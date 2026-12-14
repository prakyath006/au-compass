import { expect, test } from '@playwright/test'

test('mobile discovery shows structured evidence while keeping the composer available', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: /compare products/i }).click()
  const input = page.getByLabel(/ask about a fictional banking product/i)
  await expect(input).toBeFocused()
  await expect(input).toHaveValue('Compare Juniper Savings and Maple Savings')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Product comparison' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Juniper Savings' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Maple Savings' })).toBeVisible()
  const citation = page.locator('.evidence details').first()
  await expect(citation.locator('blockquote')).toBeHidden()
  await citation.locator('summary').focus()
  await page.keyboard.press('Enter')
  await expect(citation.locator('blockquote')).toBeVisible()
  await expect(citation.getByText('Source version')).toBeVisible()
  await expect(input).toBeInViewport()
  const pageOverflows = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(pageOverflows).toBe(false)

  await input.fill('Am I eligible for Juniper Savings for an urban branch and online application?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'More information needed' })).toBeVisible()
  const assessment = page.locator('.rule-card')
  await expect(assessment.locator(':scope > p').getByText('Unknown', { exact: true })).toBeVisible()
  await assessment.getByText('Conditions evaluated').click()
  await expect(assessment.getByText('branch = urban')).toBeVisible()
  await page.getByRole('button', { name: 'Start a new conversation' }).click()
  await expect(page.getByRole('heading', { name: 'Explore a topic' })).toBeVisible()
})

test('voice permission denial keeps the Hindi composer usable', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async () => { throw new DOMException('Permission denied', 'NotAllowedError') },
    })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Start recording' }).click()
  await expect(page.getByText('Microphone unavailable or permission denied. Use manual input.')).toBeVisible()
  await page.getByLabel('Language').selectOption('hi')
  await page.getByLabel('किसी काल्पनिक बैंकिंग उत्पाद के बारे में पूछें').fill('Alder Savings संयुक्त आवेदन')
  await page.getByRole('button', { name: 'कम्पास से पूछें' }).click()
  await expect(page.getByRole('heading', { name: 'उत्तर', exact: true })).toBeVisible()
})
