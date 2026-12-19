import { expect, type APIRequestContext, type Browser } from "@playwright/test";
import { test } from "./fixtures/isolatedBackend";
import { createEmployeeAccount } from "./helpers";
import { getHeroThemes } from "../src/pages/employee-schedule/model/heroThemes";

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

test("new employee devices start in the same daily Auto theme and retain an explicit gallery choice", async ({ browser, request, isolatedBackend }) => {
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
    await expect(dialog.getByRole("radio")).toHaveCount(getHeroThemes('en').length);
    expect(await dialog.locator('input[type="radio"] + span').evaluateAll(swatches =>
      swatches.filter(swatch => getComputedStyle(swatch).backgroundImage === "none").length)).toBe(0);
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    await expect(dialog.locator("[data-hero-theme-auto]")).toHaveAttribute("aria-pressed", "true");
    await expect(dialog.locator("[data-hero-auto-badge]")).toBeVisible();
    const preview = dialog.getByTestId("hero-theme-preview");
    await expect(preview).toHaveAttribute("data-theme-preview", /^\d{3}$/);
    const daily = (await preview.getAttribute("data-theme-preview"))!;
    await expect(page.locator("section[data-hero-theme]")).toHaveAttribute("data-hero-theme", daily);

    // Independent sign-in and browser storage; neither device has written a theme yet.
    const secondToken = await signIn(request, credentials);
    second = await newDevice(browser, isolatedBackend.url, secondToken, 390);
    const initial = await second.newPage();
    await initial.goto("/schedule");
    await expect(initial.locator("section[data-hero-theme]")).toHaveAttribute("data-hero-theme", daily);
    await initial.locator("[data-hero-theme-trigger]").click();
    const initialDialog = initial.getByRole("dialog", { name: "Schedule theme" });
    await expect(initialDialog.locator("[data-hero-theme-auto]")).toHaveAttribute("aria-pressed", "true");
    await initial.close();

    const choice = dialog.locator('input[type="radio"][value="162"]');
    await choice.check();
    await expect(dialog.locator('[data-theme-preview="162"]')).toBeVisible();

    const saved = page.waitForResponse(response => new URL(response.url()).pathname === endpoint && response.request().method() === "PUT");
    await dialog.locator("[data-hero-theme-apply]").click();
    const response = await saved;
    expect(response.ok()).toBe(true);
    expect(await response.json()).toMatchObject({ themeId: "162", activeThemeId: "162" });
    await expect(page.locator('section[data-hero-theme="162"]')).toBeVisible();

    const fresh = await second.newPage();
    await fresh.goto("/schedule");
    await expect(fresh.locator('section[data-hero-theme="162"]')).toBeVisible();
    await fresh.locator("[data-hero-theme-trigger]").click();
    const freshDialog = fresh.getByRole("dialog", { name: "Schedule theme" });
    await expect(freshDialog.locator('input[type="radio"][value="162"]')).toBeChecked();
    await expect(freshDialog.locator("[data-hero-theme-auto]")).toHaveAttribute("aria-pressed", "false");
  } finally {
    await Promise.all([first.close(), second?.close()]);
  }
});

test("daily Auto follows the account and manual selection exits it without a toast", async ({ browser, request, isolatedBackend }) => {
  test.setTimeout(60_000);
  const credentials = await createEmployeeAccount(request, "autotheme");
  const token = await signIn(request, credentials);
  expect((await request.put("/api/account-language", {
    headers: { Authorization: "Bearer " + token }, data: { language: "en" },
  })).ok()).toBe(true);
  const headers = { Authorization: "Bearer " + token };
  const initial = await request.get(endpoint, { headers });
  expect(initial.ok()).toBe(true);
  const { autoThemeId: originalDaily } = await initial.json() as { autoThemeId: string };
  expect(originalDaily).toMatch(/^\d{3}$/);
  // Match the server's ordinary daily pick so switching to Auto exercises the visual collision path.
  expect((await request.put(endpoint, { headers, data: { themeId: originalDaily } })).ok()).toBe(true);
  const first = await newDevice(browser, isolatedBackend.url, token, 390);
  let second: Awaited<ReturnType<typeof newDevice>> | undefined;
  try {
    const page = await first.newPage();
    await page.goto("/schedule");
    const trigger = page.locator("[data-hero-theme-trigger]");
    const hero = page.getByRole("region", { name: "Your upcoming shifts" });
    await trigger.click();
    const dialog = page.getByRole("dialog", { name: "Schedule theme" });
    const auto = dialog.locator("[data-hero-theme-auto]");
    await auto.click();
    await expect(auto).toHaveAttribute("aria-pressed", "true");
    const daily = await dialog.getByTestId("hero-theme-preview").getAttribute("data-theme-preview");
    expect(daily).toMatch(/^\d{3}$/);
    expect(daily).not.toBe(originalDaily);
    await expect(dialog.locator("[data-hero-auto-badge]")).toBeVisible();
    await expect(hero).toHaveAttribute("data-hero-theme", originalDaily);
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(await (await request.get(endpoint, { headers })).json()).toMatchObject({ themeId: originalDaily });
    await trigger.click();
    await expect(auto).toHaveAttribute("aria-pressed", "false");
    await auto.click();
    await expect(dialog.getByTestId("hero-theme-preview")).toHaveAttribute("data-theme-preview", daily!);
    const put = page.waitForResponse(response => new URL(response.url()).pathname === endpoint && response.request().method() === "PUT");
    await dialog.locator("[data-hero-theme-apply]").click();
    expect((await put).ok()).toBe(true);
    await expect(dialog).toHaveCount(0);
    await expect(hero).toHaveAttribute("data-hero-theme", daily!);
    await expect(page.getByText("Theme saved", { exact: true })).toHaveCount(0);
    await expect(trigger).toHaveCSS("outline-style", "none");

    const otherToken = await signIn(request, credentials);
    second = await newDevice(browser, isolatedBackend.url, otherToken, 375);
    const fresh = await second.newPage();
    await fresh.goto("/schedule");
    await expect(fresh.locator("section[data-hero-theme]")).toHaveAttribute("data-hero-theme", daily!);
    await fresh.locator("[data-hero-theme-trigger]").click();
    const reopened = fresh.getByRole("dialog", { name: "Schedule theme" });
    await expect(reopened.locator("[data-hero-theme-auto]")).toHaveAttribute("aria-pressed", "true");
    await expect(reopened.locator("[data-hero-auto-badge]")).toBeVisible();
    await reopened.locator('input[type="radio"][value="default"]').check();
    await expect(reopened.locator("[data-hero-theme-auto]")).toHaveAttribute("aria-pressed", "false");
    await expect(reopened.locator("[data-hero-auto-badge]")).toHaveCount(0);
    await reopened.locator("[data-hero-theme-apply]").click();
    await expect(reopened).toHaveCount(0);
    await expect(fresh.locator("section[data-hero-theme]")).toHaveAttribute("data-hero-theme", "default");
    // Choosing GF Blue is an explicit manual preference, not the absence of one.
    const persisted = await request.get(endpoint, { headers });
    expect(persisted.ok()).toBe(true);
    expect(await persisted.json()).toMatchObject({ themeId: "default", activeThemeId: "default" });
    const check = await first.newPage();
    await check.goto("/schedule");
    await check.locator("[data-hero-theme-trigger]").click();
    const blueDialog = check.getByRole("dialog", { name: "Schedule theme" });
    await expect(blueDialog.locator('input[type="radio"][value="default"]')).toHaveAccessibleDescription("Saved theme");
    await expect(blueDialog.locator("[data-hero-theme-auto]")).toHaveAttribute("aria-pressed", "false");
  } finally {
    await Promise.all([first.close(), second?.close()]);
  }
});
