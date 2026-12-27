import { expect, test } from '@playwright/test'

test('inspect a source and open the cited PDF page', async ({page}) => {
  await page.goto('/')
  await page.getByRole('button',{name:'Inspect citation 2, page 7'}).click()
  await expect(page.getByText('Page 7 of 12')).toBeVisible()
  await page.getByRole('button',{name:'Open page 7'}).click()
  await expect(page.getByLabel('Rendered PDF page 7')).toBeVisible()
})

test('compose a question and switch theme without overflow on mobile', async ({page}) => {
  await page.setViewportSize({width:390,height:844})
  await page.emulateMedia({colorScheme:'light'})
  await page.goto('/')
  await page.getByRole('button',{name:'Switch to dark theme'}).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  await page.getByRole('textbox',{name:'Ask a question about your documents'}).fill('What is the history of the Moon?')
  await page.getByRole('button',{name:'Send question'}).click()
  await expect(page.getByText(/couldn’t find enough supporting evidence/)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
