import { expect, test } from '@playwright/test'

test('renders a real database-backed answer and its evidence after loading', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText(/synthetic fixture mode/i)).toBeVisible()
  let releaseResponse = () => {}
  const waitForLoading = new Promise<void>(resolve => { releaseResponse = resolve })
  await page.route('**/api/v1/query', async route => {
    const response = await route.fetch()
    await waitForLoading
    await route.fulfill({ response })
  })
  await page.getByLabel(/ask about a fictional/i).fill('What is the minimum balance for Bramble Savings?')
  const pending = page.waitForResponse(response => response.url().endsWith('/api/v1/query'))
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  try {
    await expect(page.getByRole('status')).toHaveText(/searching the synthetic sources/i)
  } finally {
    releaseResponse()
  }
  const response = await pending
  expect(response.status()).toBe(200)
  const data = await response.json()
  expect(data.knowledge_release).toMatch(/^fixture-[a-f0-9]{64}$/)
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Source evidence' })).toBeVisible()
  await expect(page.getByRole('blockquote')).toHaveText(data.citations[0].excerpt)
  await expect(page.getByText(data.citations[0].url, { exact: true })).toBeVisible()
})

test('shows abstention and a safe backend validation error', async ({ page }) => {
  await page.goto('/')
  const input = page.getByLabel(/ask about a fictional/i)
  await input.fill('What is the overdraft interest rate for Bramble Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Insufficient evidence' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Source evidence' })).toHaveCount(0)
  await input.fill('My OTP is 123456')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('alert')).toHaveText('Remove sensitive information and try again.')
  await expect(input).toHaveValue('')
})

test('renders source markup literally as text', async ({ page }) => {
  await page.route('**/api/v1/query', async route => {
    const response = await route.fetch()
    expect(response.status()).toBe(200)
    const data = await response.json()
    data.citations[0].excerpt = '<strong>Synthetic markup</strong>'
    await route.fulfill({ response, json: data })
  })
  await page.goto('/')
  await page.getByLabel(/ask about a fictional/i).fill('What is the minimum balance for Bramble Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  const excerpt = page.getByRole('blockquote')
  await expect(excerpt).toHaveText('<strong>Synthetic markup</strong>')
  await expect(excerpt.locator('strong')).toHaveCount(0)
})
