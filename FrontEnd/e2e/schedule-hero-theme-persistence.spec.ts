import { expect, type APIRequestContext, type Browser } from "@playwright/test";
import { test } from "./fixtures/isolatedBackend";
import { createEmployeeAccount } from "./helpers";

const endpoint = "/api/employee/schedule/hero-theme";

async function signIn(api: APIRequestContext, credentials: { username: string; password: string }) {
  const response = await api.post("/api/auth/login", { data: credentials });
  expect(response.ok()).toBe(true);
  return (await response.json() as { accessToken: string }).accessToken;
}

async function newDevice(browser: Browser, baseURL: string, accessToken: string, width: number) {
  const context = await browser.newContext({
    baseURL, viewport: { width, height: 750 }, reducedMotion: "reduce",
    locale: "en-US", serviceWorkers: "block",
  });
  await context.addInitScript(token => {
    localStorage.setItem("gf3.auth.access-token", token);
    sessionStorage.setItem("gf3.pwa.install.dismissed", "1");
  }, accessToken);
  return context;
}

test("a saved schedule theme follows the employee account to a fresh device", async ({ browser, request, isolatedBackend }) => {
  test.setTimeout(60_000);
  const { username, password } = await createEmployeeAccount(request, "theme");
  const credentials = { username, password };
  const firstToken = await signIn(request, credentials);
  const language = await request.put("/api/account-language", {
    headers: { Authorization: `Bearer ${firstToken}` }, data: { language: "en" },
  });
  expect(language.ok()).toBe(true);
  const first = await newDevice(browser, isolatedBackend.url, firstToken, 320);
  let second: Awaited<ReturnType<typeof newDevice>> | undefined;
  try {
    const page = await first.newPage();
    await page.goto("/schedule");
    const trigger = page.locator("[data-hero-theme-trigger]");
    await expect(trigger).toBeVisible();
    await trigger.click();
    const dialog = page.getByRole("dialog", { name: "Schedule theme" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("radio")).toHaveCount(101);
    expect(await dialog.locator('input[type="radio"] + span').evaluateAll(swatches =>
      swatches.filter(swatch => getComputedStyle(swatch).backgroundImage === "none").length)).toBe(0);
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    await expect(dialog.locator('input[type="radio"][value="default"]')).toBeChecked();
    const choice = dialog.locator('input[type="radio"][value="022"]');
    await choice.check();
    await expect(dialog.locator('[data-theme-preview="022"]')).toBeVisible();

    const saved = page.waitForResponse(response => new URL(response.url()).pathname === endpoint && response.request().method() === "PUT");
    await dialog.locator("[data-hero-theme-apply]").click();
    const response = await saved;
    expect(response.ok()).toBe(true);
    expect(await response.json()).toEqual({ themeId: "022" });
    await expect(page.locator('section[data-hero-theme="022"]')).toBeVisible();

    // A separate browser context and a fresh login: no cookies or browser storage are copied.
    const secondToken = await signIn(request, credentials);
    second = await newDevice(browser, isolatedBackend.url, secondToken, 390);
    const fresh = await second.newPage();
    await fresh.goto("/schedule");
    await expect(fresh.locator('section[data-hero-theme="022"]')).toBeVisible();
    await fresh.locator("[data-hero-theme-trigger]").click();
    const freshDialog = fresh.getByRole("dialog", { name: "Schedule theme" });
    await expect(freshDialog.locator('input[type="radio"][value="022"]')).toBeChecked();
  } finally {
    await Promise.all([first.close(), second?.close()]);
  }
});
