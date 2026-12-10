import { HubConnectionBuilder, HttpTransportType } from "@microsoft/signalr";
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
    const language = await page.request.put("/api/account-language", { headers, data: { language: "en" } });
    expect(language.ok()).toBe(true);
    // Seed only the first tab. The second tab must inherit the same PC session from storage.
    await page.addInitScript(({ origin, accessToken }) => {
      if (location.origin === origin) localStorage.setItem("gf3.auth.access-token", accessToken);
    }, { origin: isolatedBackend.url, accessToken: managerAccessToken });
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
    // Client-side transitions keep the owner session mounted and conserve its API budget.
    const ownerBack = page.getByRole("button", { name: "Back", exact: true });
    await ownerBack.click();
    await expect(edit).toBeEnabled();
    await edit.click();
    await expect(other.getByRole("dialog", { name: "Edit schedule", exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Edit Schedule", exact: true }).click();
    await page.getByRole("dialog", { name: "Edit schedule", exact: true }).getByRole("button", { name: "Edit", exact: true }).click();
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
    await ownerBack.click();
    await expect(page).toHaveURL(new RegExp(`/graphs/${locked}$`));
    await observer.setOffline(false);
    await expect(edit).toBeEnabled({ timeout: 25_000 });
  } finally {
    await observer.close();
  }
});

test("three managers contest a schedule and release only their own connections", async ({ request, isolatedBackend }) => {
  const { managerAccessToken } = await createEmployeeAccount(request, "lock-contenders");
  const post = async (path: string, data: object, token?: string) => {
    const response = await request.post(isolatedBackend.url + path, { data, headers: token ? { Authorization: `Bearer ${token}` } : {} });
    expect(response.ok(), path + " returned " + response.status()).toBe(true);
    return response.json();
  };
  const container = await post("/api/containers", { name: "Concurrent editing" }, managerAccessToken);
  const shop = await post("/api/shops", { name: "Concurrent shop", address: "Test" }, managerAccessToken);
  const graph = (month: number) => ({
    name: "Schedule " + month, year: 2027, month, shopId: shop.id, publicationStatus: "public", allowSwap: true,
    peoplePerShift: 1, shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00",
    maxHoursPerEmpMonth: 160, maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10,
  });
  const graphApi = `/api/containers/${container.id}/graphs`;
  const target = (graphId: number) => ({ resourceType: "schedule", resourceId: `${container.id}:${graphId}`, containerId: container.id, graphId });
  const first = target((await post(graphApi, graph(1), managerAccessToken)).id);
  const second = target((await post(graphApi, graph(2), managerAccessToken)).id);
  const managers = await Promise.all(["Ada", "Bea", "Cora"].map(async name => {
    const password = "824681";
    await post("/api/manager-profile/managers", { userName: name, displayName: name, password }, managerAccessToken);
    const login = await post("/api/auth/login", { username: name, password });
    const pc = await post("/api/auth/manager-mode", { mode: "pc" }, login.accessToken);
    return { name, token: pc.accessToken, connection: new HubConnectionBuilder().withUrl(isolatedBackend.url + "/api/realtime/presence",
      { accessTokenFactory: () => pc.accessToken, transport: HttpTransportType.LongPolling }).build() };
  }));
  try {
    await Promise.all(managers.map(manager => manager.connection.start()));
    const acquire = (manager: typeof managers[number], schedule: typeof first) =>
      manager.connection.invoke<{ lockedBy: string; sequence: number }[]>("SetManagerEditLocks", [schedule]);
    const states = await Promise.all(managers.map(manager => acquire(manager, first)));
    const owners = states.map(([state]) => state.lockedBy);
    expect(new Set(owners).size).toBe(1);
    const winner = managers.find(manager => manager.name === owners[0])!;
    expect(winner).toBeDefined();
    const [next, independent] = managers.filter(manager => manager !== winner);
    const scheduleUrl = `${isolatedBackend.url}${graphApi}/${first.graphId}`;
    const rename = (manager: typeof winner, name: string) => request.put(scheduleUrl, {
      headers: { Authorization: `Bearer ${manager.token}` }, data: { ...graph(1), name },
    });
    const readName = async () => {
      const response = await request.get(scheduleUrl, { headers: { Authorization: `Bearer ${next.token}` } });
      expect(response.ok()).toBe(true);
      return (await response.json()).name;
    };
    const denied = await rename(next, "Rejected edit");
    expect(denied.status()).toBe(409);
    expect((await denied.json()).type).toBe("edit_lock_conflict");
    expect(await readName()).toBe("Schedule 1");
    expect((await rename(winner, "Owner edit")).status()).toBe(204);
    expect(await readName()).toBe("Owner edit");
    expect((await acquire(independent, second))[0].lockedBy).toBe(independent.name);
    await winner.connection.stop();
    await expect.poll(async () => (await acquire(next, first))[0].lockedBy).toBe(next.name);
    const active = await next.connection.invoke<{
      sequence: number;
      states: { graphId: number; lockedBy: string; sequence: number }[];
    }>("GetActiveScheduleEditLocks");
    expect(active.sequence).toBeGreaterThanOrEqual(Math.max(...states.flat().map(state => state.sequence)));
    expect(active.states).toEqual(expect.arrayContaining([
      expect.objectContaining({ graphId: first.graphId, lockedBy: next.name, sequence: active.sequence }),
      expect.objectContaining({ graphId: second.graphId, lockedBy: independent.name, sequence: active.sequence }),
    ]));
  } finally {
    await Promise.all(managers.map(manager => manager.connection.stop()));
  }
});
