import { expect, test } from '@playwright/test'

test('helpful, unhelpful, duplicate prevention, widget mode, and mobile responsiveness', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')

  // 1. Helpful feedback + duplicate replay blocked at API + zero mobile horizontal overflow
  let capturedPayload: { session_id: string; answer_ref: string } | null = null
  page.on('response', async res => {
    if (res.url().endsWith('/api/v1/query') && res.status() === 200) {
      const body = await res.json()
      if (body.answer_ref) capturedPayload = { session_id: body.session_id, answer_ref: body.answer_ref }
    }
  })

  await page.getByLabel(/ask about a fictional banking product/i).fill('What is the monthly minimum balance for Maple Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
  const fbRegion = page.getByRole('region', { name: 'Answer feedback' })
  await expect(fbRegion).toBeVisible()
  const overflows = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(overflows).toBe(false)

  await fbRegion.getByRole('button', { name: 'Helpful', exact: true }).click()
  await expect(fbRegion.getByRole('status')).toHaveText('Feedback recorded. Thank you.')

  expect(capturedPayload).not.toBeNull()
  const replay = await page.request.post('/api/v1/feedback', {
    data: { ...capturedPayload!, rating: 'helpful', reason: 'none' },
  })
  expect(replay.status()).toBe(409)

  // 2. Unhelpful feedback with predefined reason
  await page.getByLabel(/ask about a fictional banking product/i).fill('What is the monthly minimum balance for Juniper Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(fbRegion.getByRole('button', { name: 'Not helpful', exact: true })).toBeVisible()
  await fbRegion.getByRole('button', { name: 'Not helpful', exact: true }).click()
  await fbRegion.getByRole('button', { name: 'Information appears outdated' }).click()
  await expect(fbRegion.getByRole('status')).toHaveText('Feedback recorded. Thank you.')

  // 3. Embedded widget surface verification
  await page.setViewportSize({ width: 420, height: 680 })
  await page.goto('/?embed=1')
  await expect(page.locator('main.embedded')).toBeVisible()
  await page.getByLabel(/ask about a fictional banking product/i).fill('What is a bank statement?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: 'Answer', exact: true })).toBeVisible()
})

test('knowledge gaps, RBAC permissions, and integrated release workflow in admin dashboard', async ({ page }) => {
  const monitor = process.env.COMPASS_MONITOR_TOKEN
  const refresh = process.env.COMPASS_REFRESH_TOKEN
  const review = process.env.COMPASS_REVIEW_TOKEN
  const publish = process.env.COMPASS_PUBLISH_TOKEN
  if (!monitor || !refresh || !review || !publish) {
    throw new Error('Configure all four disposable admin role tokens for integrated browser test')
  }

  // Trigger an abstained gap query first
  await page.goto('/')
  await page.getByLabel(/ask about a fictional banking product/i).fill('What is cryptocurrency custody?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.getByRole('heading', { name: /insufficient evidence/i })).toBeVisible()

  // Monitor role inspects Knowledge gaps and feedback
  await page.goto('/?admin=1')
  await page.getByLabel('Administrator token').fill(monitor)
  await page.getByRole('button', { name: 'Sign in' }).click()
  const gapsSection = page.locator('#operations-gaps')
  await expect(gapsSection).toBeVisible()
  await expect(gapsSection.getByText('Denominator: submitted feedback only')).toBeVisible()

  // Trigger refresh -> approve -> activate -> verify updated answer -> verify safe rollback rejection
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.getByLabel('Administrator token').fill(refresh)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByLabel('Synthetic scenario').selectOption('updated')
  await page.getByRole('button', { name: 'Queue refresh' }).click()
  await expect(page.getByRole('status')).toContainText('Action recorded')

  const approveCard = page.locator('#operations-approvals')
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.getByLabel('Administrator token').fill(review)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(approveCard.getByRole('button', { name: 'Approve rule' }).first()).toBeVisible({ timeout: 20_000 })
  await approveCard.getByLabel('Review rationale').fill('Browser consolidated lifecycle verification')
  while (await approveCard.getByRole('button', { name: 'Approve rule' }).count() > 0) {
    await approveCard.getByRole('button', { name: 'Approve rule' }).first().click()
    await expect(page.getByRole('status')).toContainText('Action recorded')
  }

  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.getByLabel('Administrator token').fill(publish)
  await page.getByRole('button', { name: 'Sign in' }).click()
  const releasesCard = page.locator('#operations-releases')
  await releasesCard.getByRole('button', { name: 'Activate release' }).first().click()
  await expect(page.getByRole('status')).toContainText('Action recorded')
  await releasesCard.getByRole('button', { name: 'Attempt safe rollback' }).first().click()
  await expect(page.getByRole('status')).toContainText('Rollback declined')

  // Verify updated rule is immediately served
  await page.goto('/')
  await page.getByLabel(/ask about a fictional banking product/i).fill('What is the monthly minimum balance for Juniper Savings?')
  await page.getByRole('button', { name: 'Ask Compass' }).click()
  await expect(page.locator('.answer-claims')).toContainText('10000')
})
