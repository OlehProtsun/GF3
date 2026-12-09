import { expect } from "@playwright/test";
import { test } from "./fixtures/isolatedBackend";
import { createEmployeeAccount, loginWithCredentials } from "./helpers";

test("foreign editor is observed by cold container and profile views", async ({ page, browser, isolatedBackend, isMobile }, testInfo) => {
  test.skip(isMobile, "PC manager workspaces");
  test.setTimeout(90_000);
  const { managerAccessToken } = await createEmployeeAccount(page.request, "schedule-lock");
  const headers = { Authorization: `Bearer ${managerAccessToken}` };
  const create = async (url: string, data: object) => {
    const response = await page.request.post(url, { data, headers });
    expect(response.ok(), `${url} returned ${response.status()}: ${await response.text()}`).toBe(true);
    return response.json();
  };
  const { id: containerId } = await create("/api/containers", { name: "Schedule locks" });
  const { id: shopId } = await create("/api/shops", { name: "Schedule lock shop", address: "Test address" });
  await create("/api/manager-profile/managers", { userName: "lock-observer", displayName: "Lock observer", password: "824681" });
  const graphUrl = `/container/${containerId}/graphs`;
  const graph = {
    year: 2027, month: 1, shopId, publicationStatus: "public", allowSwap: true,
    peoplePerShift: 1, shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00",
    maxHoursPerEmpMonth: 160, maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10,
  };
  const graphApi = `/api/containers/${containerId}/graphs`;
  const { id: locked } = await create(graphApi, { ...graph, name: "Locked schedule" });
  await create(graphApi, { ...graph, month: 2, name: "Free schedule" });
  const observer = await browser.newContext({ baseURL: isolatedBackend.url, viewport: { width: 1440, height: 900 } });
  try {
    await loginWithCredentials(page, "manager", "123456");
    await page.goto(`${graphUrl}/${locked}/edit`);
    await expect(page.getByRole("button", { name: "Add manual column on the left" })).toBeVisible();
    const other = await observer.newPage();
    await other.emulateMedia({ reducedMotion: "reduce" });
    await other.addInitScript(() => {
      const Socket = window.WebSocket;
      const presenceSockets = new Set<WebSocket>();
      window.WebSocket = class extends Socket {
        constructor(url: string | URL, protocols?: string | string[]) {
          super(url, protocols);
          if (String(url).includes("/realtime/presence")) {
            presenceSockets.add(this);
            this.addEventListener("close", () => presenceSockets.delete(this), { once: true });
          }
        }
      };
      document.addEventListener("disconnect-presence", () => {
        for (const socket of presenceSockets) socket.close();
      });
    });
    await loginWithCredentials(other, "lock-observer", "824681");
    const containerUrl = `/container?openContainerId=${containerId}`;
    await other.goto(containerUrl);
    const tile = other.getByRole("button", { name: "Open schedule Locked schedule" });
    await expect(tile).toContainText("Profile view only");
    await expect(other.getByRole("button", { name: "Open schedule Free schedule" })).not.toContainText("Profile view only");
    await tile.screenshot({ path: testInfo.outputPath("locked-container-desktop.png"), animations: "disabled", scale: "css" });
    await other.getByText("MultiOpen", { exact: true }).click();
    const overlayLabel = (await tile.getByText("Profile view only").boundingBox())!;
    await other.mouse.click(overlayLabel.x + overlayLabel.width / 2, overlayLabel.y + overlayLabel.height / 2);
    await expect(other).toHaveURL(new RegExp(`/graphs/${locked}$`));
    const edit = other.getByRole("button", { name: "Edit Schedule", exact: true });
    await expect(edit).toBeDisabled();
    await expect(other.getByText("Currently being edited by another manager")).toBeVisible();
    await edit.locator("..").screenshot({ path: testInfo.outputPath("locked-profile-desktop.png"), animations: "disabled", scale: "css" });
    await other.setViewportSize({ width: 390, height: 844 });
    await edit.locator("..").screenshot({ path: testInfo.outputPath("locked-profile-phone.png"), animations: "disabled", scale: "css" });
    await other.goto(containerUrl);
    await expect(tile).toContainText("Profile view only");
    await tile.screenshot({ path: testInfo.outputPath("locked-container-phone.png"), animations: "disabled", scale: "css" });
    await tile.press("Enter");
    await expect(edit).toBeDisabled();

    await other.goto(`${graphUrl}/${locked}/edit`);
    await expect(other.getByText(/currently being edited by/i)).toBeVisible();
    await expect(other.getByRole("button", { name: "Add manual column on the left" })).toHaveCount(0);
    await other.getByRole("button", { name: "Back to schedule" }).click();
    await expect(edit).toBeDisabled();
    await page.goto(`${graphUrl}/${locked}`);
    await expect(edit).toBeEnabled();
    await edit.click();
    await expect(other.getByRole("dialog", { name: "Edit schedule", exact: true })).toBeVisible();

    await page.goto(`${graphUrl}/${locked}/edit`);
    await expect(page.getByRole("button", { name: "Add manual column on the left" })).toBeVisible();
    await expect(other.getByRole("dialog", { name: "Edit schedule", exact: true })).toHaveCount(0);
    await expect(edit).toBeDisabled();
    const sameManager = await page.context().newPage();
    try {
      await sameManager.goto(`${graphUrl}/${locked}/edit`);
      await expect(sameManager.getByRole("button", { name: "Add manual column on the left" })).toBeVisible();
    } finally {
      await sameManager.close();
    }
    await expect(edit).toBeDisabled();
    await observer.setOffline(true);
    await other.evaluate(() => document.dispatchEvent(new Event("disconnect-presence")));
    await expect(other.getByText("Checking edit access", { exact: true })).toBeVisible();
    await page.goto(`${graphUrl}/${locked}`);
    await observer.setOffline(false);
    await expect(edit).toBeEnabled({ timeout: 25_000 });
  } finally {
    await observer.close();
  }
});
