import { expect, test } from '@playwright/test';
import { authorize } from './fact-helpers';

test('Android zero-offset device zone loads the actual home APIs as UTC', async ({ page }) => {
  await page.addInitScript(() => {
    const original = Intl.DateTimeFormat.prototype.resolvedOptions;
    Intl.DateTimeFormat.prototype.resolvedOptions = function () {
      return { ...original.call(this), timeZone: '+00:00' };
    };
  });
  const overview = page.waitForResponse(r => r.url().includes('/home/overview?'));
  const statistics = page.waitForResponse(r => r.url().includes('/home/statistics?'));
  await authorize(page);
  for (const response of await Promise.all([overview, statistics])) {
    expect(response.ok()).toBeTruthy();
    expect(new URL(response.url()).searchParams.get('timezone')).toBe('UTC');
  }
  await expect(page.getByRole('button', { name: '学习记录', exact: true })).toBeVisible();
});
