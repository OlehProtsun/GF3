import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  testMatch: [
    "**/pwa-launch.spec.ts", "**/employee-install-guide.spec.ts", "**/communications-media.spec.ts",
    ...(process.env.GF3_FULL === "false"
      ? ["**/login-keypad.spec.ts", "**/login-phone-pin-dialog.spec.ts", "**/session-errors.spec.ts"]
      : []),
  ],
  outputDir: "../GF3.Tests/TestResults/playwright",
  workers: 2,
  forbidOnly: Boolean(process.env.CI),
  use: {
    baseURL: "http://127.0.0.1:5199",
    serviceWorkers: "block",
    trace: process.env.CI ? "retain-on-failure" : "on-first-retry",
    screenshot: "only-on-failure",
  },
  webServer: {
    command: "node scripts/playwright-preview.mjs 5199",
    url: "http://127.0.0.1:5199/version.json",
    reuseExistingServer: false,
    timeout: 120_000,
  },
  projects: [
    { name: "chromium", grepInvert: /@android-install/, use: { ...devices["Desktop Chrome"] } },
    { name: "webkit-iphone-x", grepInvert: /@android-install/, use: { ...devices["iPhone X"] } },
    // The smoke verifier requires a pass for every discovered test, including Android PWA install.
    { name: "mobile-chrome", grep: /@android-install/, use: { ...devices["Pixel 7"] } },
  ],
});
