import { expect, test, type Page } from "@playwright/test";

const apiUrl = /^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?\/api\//;
const installTitle = "Add GF to your home screen";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", route => ["localhost", "127.0.0.1", "[::1]"].includes(new URL(route.request().url()).hostname)
    ? route.fallback() : route.abort("blockedbyclient"));
});

async function mockEmployee(page: Page, mode: "browser" | "media" | "ios" = "browser") {
  const launches: string[] = [];
  await page.addInitScript(displayMode => {
    localStorage.setItem("gf3.auth.access-token", "pwa-test-only");
    if (displayMode === "ios") Object.defineProperty(navigator, "standalone", { value: true });
    if (displayMode === "media") {
      const matchMedia = window.matchMedia.bind(window);
      window.matchMedia = query => query === "(display-mode: standalone)"
        ? Object.assign(new EventTarget(), { media: query, matches: true }) as MediaQueryList
        : matchMedia(query);
    }
  }, mode);
  await page.route(apiUrl, async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/employee-launches") {
      launches.push(route.request().postDataJSON().mode);
      return route.fulfill({ status: 204 });
    }
    if (path.endsWith("/negotiate")) return route.fulfill({ status: 503 });
    const body = path === "/api/auth/session" ? { role: "employee", employeeId: 1, userName: "worker", displayName: "Test Worker" }
      : path === "/api/account-language" ? { language: "en" } : [];
    await route.fulfill({ json: body });
  });
  return launches;
}

test("browser install opens the employee guide and records only document launches", async ({ page }, testInfo) => {
  const launches = await mockEmployee(page);
  await page.goto("/swap");
  const install = page.getByRole("dialog", { name: installTitle });
  await expect(install).toBeVisible();
  await expect.poll(() => launches).toEqual(["browser"]);
  await install.getByRole("button", { name: "Install", exact: true }).click();
  await expect(page).toHaveURL(/\/install\?topic=getting-started$/);
  const language = page.getByRole("dialog", { name: "Choose your language" });
  await expect(language).toBeVisible();
  await language.getByRole("radio", { name: /English/ }).check();
  await language.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Install on your phone" })).toBeVisible();
  await expect(install).toHaveCount(0);
  const platform = testInfo.project.name === "mobile-chrome" ? "Android" : "iPhone / iOS";
  await expect(page.getByRole("button", { name: platform, exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(launches).toEqual(["browser"]);
  await page.reload();
  await expect(language).toBeVisible();
  await expect.poll(() => launches).toEqual(["browser", "browser"]);
});

test("Android consumes an early install offer on the click and never prompts on history navigation", { tag: "@android-install" }, async ({ page }) => {
  await mockEmployee(page);
  await page.route(/\/api\/auth\/session$/, async route => {
    const intercepted = await page.evaluate(() => {
      const offer = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
        prompt: () => {
          const calls = JSON.parse(sessionStorage.getItem("mock-install-calls") ?? "[]") as unknown[];
          calls.push({ path: location.pathname, active: navigator.userActivation.isActive });
          sessionStorage.setItem("mock-install-calls", JSON.stringify(calls));
          return Promise.resolve({ outcome: "dismissed", platform: "" });
        },
        userChoice: new Promise(() => {}),
      });
      window.dispatchEvent(offer);
      return offer.defaultPrevented;
    });
    expect(intercepted).toBe(true);
    await route.fallback();
  });
  const calls = () => page.evaluate(() => JSON.parse(sessionStorage.getItem("mock-install-calls") ?? "[]"));
  await page.goto("/swap");
  const install = page.getByRole("dialog", { name: installTitle });
  await expect(install).toBeVisible();
  expect(await calls()).toEqual([]);
  await install.getByRole("button", { name: "Install", exact: true }).click();
  await expect(page).toHaveURL(/\/install\?topic=getting-started$/);
  const expectedCalls = [{ path: "/swap", active: true }];
  expect(await calls()).toEqual(expectedCalls);

  await page.goBack();
  await expect(page).toHaveURL(/\/swap$/);
  await expect(install).toHaveCount(0);
  await page.goForward();
  await expect(page).toHaveURL(/\/install\?topic=getting-started$/);
  await page.reload();
  await expect(page.getByRole("dialog", { name: "Choose your language" })).toBeVisible();
  await expect(install).toHaveCount(0);
  expect(await calls()).toEqual(expectedCalls);
});

test("Not now survives reload in the same tab and leaves a fresh tab eligible", async ({ page, context }) => {
  const launches = await mockEmployee(page);
  await page.goto("/swap");
  const install = page.getByRole("dialog", { name: installTitle });
  await install.getByRole("button", { name: "Not now" }).click();
  await expect(install).toHaveCount(0);
  await page.reload();
  await expect(page.locator("[data-employee-content]")).toBeVisible();
  await expect(install).toHaveCount(0);
  await expect.poll(() => launches).toEqual(["browser", "browser"]);

  const fresh = await context.newPage();
  try {
    await fresh.route("**/*", route => ["localhost", "127.0.0.1", "[::1]"].includes(new URL(route.request().url()).hostname) ? route.fallback() : route.abort());
    await mockEmployee(fresh);
    await fresh.goto("/swap");
    await expect(fresh.getByRole("dialog", { name: installTitle })).toBeVisible();
  } finally { await fresh.close(); }
});

test("pwa cold launch draws before React and exits after the employee route is ready", async ({ page, browserName }) => {
  const launches = await mockEmployee(page, browserName === "webkit" ? "ios" : "media");
  await page.emulateMedia({ reducedMotion: browserName === "webkit" ? "reduce" : "no-preference" });
  let release!: () => void;
  const reactAllowed = new Promise<void>(resolve => { release = resolve; });
  await page.route(/\/(?:src\/main\.tsx|assets\/app-[^/]+\.js)(?:\?|$)/, async route => {
    await reactAllowed;
    await route.continue();
  });
  try {
    await page.goto("/install", { waitUntil: "commit" });
    const splash = page.locator("#gf3-startup-splash");
    await expect(splash).toBeVisible();
    await expect(splash).toHaveCSS("background-color", "rgb(243, 244, 246)");
    await expect(splash).toHaveCSS("pointer-events", "none");
    await expect(page.locator("#root")).toBeEmpty();
    release();
    await expect(page.getByRole("dialog", { name: "Choose your language" })).toBeVisible();
    await expect(splash).toHaveCount(0);
    await page.goto("/swap");
    await expect(page.locator("[data-employee-content]")).toBeVisible();
    await expect(page.getByRole("dialog", { name: installTitle })).toHaveCount(0);
    await expect(splash).toHaveCount(0);
    await expect.poll(() => launches).toEqual(["pwa", "pwa"]);
  } finally { release(); }
});

test("standalone pwa login redirect still finishes the startup splash", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, "standalone", { value: true }));
  await page.route(apiUrl, route => route.fulfill({ status: 401 }));
  await page.goto("/install");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.locator("#gf3-startup-splash")).toHaveCount(0);
  await expect(page.getByRole("dialog", { name: installTitle })).toHaveCount(0);
  // Intentionally red after the actual assertions, on this isolated non-release branch only.
  expect(await page.locator("#gf3-startup-splash").count(), "GF3_LAB_EXPECTED_NEGATIVE_CONTROL").toBe(1);
});
