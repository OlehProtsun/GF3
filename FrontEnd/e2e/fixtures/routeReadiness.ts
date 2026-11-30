import { expect, type Locator } from "@playwright/test";

export async function expectRouteReady(content: Locator, path: string) {
  await expect(content, `${path} should render the requested route`).toBeVisible({ timeout: 20_000 });
}
