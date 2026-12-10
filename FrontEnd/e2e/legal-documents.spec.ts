import { expect, test } from "@playwright/test";

const pages = ['index', 'regulamin', 'polityka-prywatnosci', 'pliki-cookies', 'zasady-korzystania', 'podwykonawcy', 'bezpieczenstwo'];

test("all legal pages serve real anonymous HTML, cross-links and printable mobile text", async ({ page, request, isMobile, browserName }, testInfo) => {
  for (const name of pages) {
    const response = await page.goto(`/legal/${name}.html`);
    expect(response?.status()).toBe(200);
    expect(response?.headers()['content-type']).toContain('text/html');
    await expect(page.locator('html')).toHaveAttribute('lang', 'pl');
    await expect(page.locator('h1')).toBeVisible();
    expect(page.url()).toContain(`/legal/${name}.html`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    for (const link of await page.locator('a[href^="/legal/"]').evaluateAll(links => [...new Set(links.map(link => link.getAttribute('href')!))])) {
      expect((await request.get(link)).status()).toBe(200);
    }
    const height = await page.locator('html').evaluate(element => element.scrollHeight);
    if (height < 30_000) {
      await page.screenshot({ path: testInfo.outputPath(`${name}.png`), fullPage: true, scale: 'css' });
    } else {
      // Complete regulations exceed WebKit's maximum screenshot dimension on phones.
      for (const [part, top] of [['top', 0], ['middle', height / 2], ['bottom', height]] as const) {
        await page.evaluate(y => window.scrollTo(0, y), top);
        await page.screenshot({ path: testInfo.outputPath(`${name}-${part}.png`), scale: 'css' });
      }
      await page.evaluate(() => window.scrollTo(0, 0));
    }
  }
  await page.emulateMedia({ media: 'print' });
  await expect(page.locator('h1')).toBeVisible();
  await expect(page.locator('header')).toBeHidden();
  await page.emulateMedia({ media: 'screen' });
  if (isMobile || browserName === 'webkit') await page.locator('.skip').focus();
  else await page.keyboard.press('Tab');
  await expect(page.locator('.skip')).toBeFocused();
  await page.keyboard.press('Enter');
  expect(page.url()).toContain('#tresc');
});

test("phone sign-in legal links are reachable in the card", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.clear();
    localStorage.setItem('gf3.auth.password-mode', 'phone');
  });
  await page.goto('/login');
  const links = page.getByRole('navigation', { name: /^(Legal documents|Dokumenty prawne|Юридичні документи)$/ });
  await expect(links).toBeVisible();
  for (const link of await links.getByRole('link').all()) {
    await link.scrollIntoViewIfNeeded();
    await expect(link).toBeInViewport();
  }
});

test("legal links can be reached on a short phone screen", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.addInitScript(() => {
    localStorage.clear();
    localStorage.setItem('gf3.auth.password-mode', 'phone');
  });
  await page.goto('/login');
  const nav = page.getByRole('navigation', { name: /^(Legal documents|Dokumenty prawne|Юридичні документи)$/ });
  await expect(nav).toBeVisible();
  for (const link of await nav.getByRole('link').all()) {
    await link.scrollIntoViewIfNeeded();
    await expect(link).toBeInViewport();
    await link.focus();
    await expect(link).toBeFocused();
  }
});

test("employee profile legal links survive collapsed mobile tabs", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 720 });
  await page.addInitScript(() => {
    localStorage.setItem('gf3.auth.access-token', 'synthetic-legal-ui');
    sessionStorage.setItem('gf3.pwa.install.dismissed', '1');
  });
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (!path.startsWith('/api/')) return route.continue();
    let body: unknown = [];
    if (path === '/api/auth/session') body = { role: 'employee', employeeId: 1, userName: 'synthetic', displayName: 'Synthetic' };
    if (path === '/api/employee-profile/me') body = { employeeId: 1, username: 'synthetic', displayName: 'Synthetic' };
    if (path === '/api/account-language') body = { language: 'en' };
    if (path === '/api/employee-ui-state') body = { readNotificationIds: [], scheduleColumnOrders: {}, pinnedSwapIds: [] };
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
  });
  await page.goto('/profile');
  await expect(page.getByRole('heading', { name: 'Account details', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Collapse navigation', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Open navigation', exact: true })).toBeVisible();
  const links = page.getByRole('navigation', { name: /^(Legal documents|Dokumenty prawne|Юридичні документи)$/ });
  const legalLinks = links.getByRole('link');
  await expect(legalLinks).toHaveCount(3);
  for (const link of await legalLinks.all()) {
    await link.scrollIntoViewIfNeeded();
    await expect(link).toBeInViewport();
  }
});
