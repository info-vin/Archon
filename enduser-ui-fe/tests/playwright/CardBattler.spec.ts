import { test, expect } from '@playwright/test';

test('verify Archon AI Readiness Tabletop loads with 0 404s and real assets', async ({ page }) => {
  const failedAssets: string[] = [];
  page.on('response', (resp) => {
    if (resp.url().includes('/games/reigns/') && resp.status() >= 400) {
      failedAssets.push(`${resp.status()} ${resp.url()}`);
    }
  });

  await page.goto('/#/game/card-battler');
  await expect(page.getByRole('heading', { name: /Archon: AI 導入決策沙盤/ })).toBeVisible({ timeout: 15000 });

  const brokenImages = await page.evaluate(() =>
    Array.from(document.images)
      .filter((img) => !img.complete || img.naturalWidth === 0)
      .map((img) => img.src),
  );
  expect(brokenImages).toEqual([]);
  expect(failedAssets).toEqual([]);
});
