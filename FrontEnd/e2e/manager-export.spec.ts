import { expect, type Download } from "@playwright/test";
import { test } from "./fixtures/isolatedBackend";
import { createEmployeeAccount, loginWithCredentials } from "./helpers";

test("manager profiles download Excel and separate PDFs for persisted schedules", async ({ page }) => {
  test.setTimeout(90_000);
  const anonymous = await page.request.get("/api/containers/1/graphs/1/export/pdf");
  expect(anonymous.status()).toBe(401);
  const employee = await createEmployeeAccount(page.request, "manager-export");
  const headers = { Authorization: `Bearer ${employee.managerAccessToken}` };
  const create = async (path: string, data: object) => {
    const response = await page.request.post(path, { headers, data });
    expect(response.ok(), await response.text()).toBe(true);
    return (await response.json()).id as number;
  };
  const containerId = await create("/api/containers", { name: "PDF export test" });
  const shopId = await create("/api/shops", { name: "Export shop", address: "Export street" });
  const root = `/api/containers/${containerId}/graphs`;
  const draft = {
    shopId, year: 2026, month: 12, publicationStatus: "private",
    shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00", peoplePerShift: 1,
    maxHoursPerEmpMonth: 160, maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10,
  };
  const first = await create(root, {
    ...draft, name: "First schedule",
    note: '[[GF3_GRAPH_META:{"m":[[1,"Manual A",{"1":"alpha"}],[2,"Manual B",{"1":"beta"}]],"o":[-2,-1]}]]',
  });
  const second = await create(root, {
    ...draft, name: "Second schedule",
    note: '[[GF3_GRAPH_META:{"m":[[1,"Manual C",{"1":"gamma"}]]}]]',
  });
  const employeeLogin = await page.request.post("/api/auth/login", {
    data: { username: employee.username, password: employee.password },
  });
  expect(employeeLogin.ok()).toBe(true);
  const employeeToken = (await employeeLogin.json()).accessToken as string;
  const denied = await page.request.get(`${root}/${first}/export/pdf`, {
    headers: { Authorization: `Bearer ${employeeToken}` },
  });
  expect(denied.status()).toBe(403);

  await loginWithCredentials(page, "manager", "123456");
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "share", {
      value: () => { throw new Error("Manager downloads must not open the share dialog"); },
      configurable: true,
    });
  });

  await page.goto(`/container/${containerId}/graphs/${first}`);
  const schedulePdf = page.getByRole("button", { name: "Export schedule to PDF" });
  await expect(schedulePdf).toBeEnabled();
  const firstDownload = page.waitForEvent("download");
  await schedulePdf.click();
  expect((await firstDownload).suggestedFilename()).toMatch(new RegExp(`^GF3_Graph_${first}_.+\\.pdf$`));
  const singleExcel = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export to Excel" }).click();
  expect((await singleExcel).suggestedFilename()).toMatch(/\.xlsx$/);
  await expect(page.getByRole("button", { name: /export.*code/i })).toHaveCount(0);

  await page.goto(`/container?openContainerId=${containerId}`);
  const containerPdf = page.getByRole("button", { name: "Export container schedules to PDF" });
  await expect(containerPdf).toBeEnabled();
  const downloads: Download[] = [];
  page.on("download", download => downloads.push(download));
  await containerPdf.click();
  const individual = page.getByText("Download PDF files individually", { exact: true });
  await expect(individual).toBeVisible();
  await expect(containerPdf).toBeEnabled();
  await expect.poll(() => downloads.length).toBeGreaterThan(0);
  for (const [id, label] of [[first, "First schedule"], [second, "Second schedule"]] as const) {
    const matches = (file: Download) => new RegExp(`^GF3_Graph_${id}_.+\\.pdf$`).test(file.suggestedFilename());
    if (!downloads.some(matches)) {
      if (!await page.getByRole("button", { name: new RegExp(label + " \\(") }).isVisible()) await individual.click();
      const retry = page.waitForEvent("download", matches);
      await page.getByRole("button", { name: new RegExp(label + " \\(") }).click();
      await retry;
    }
    expect(downloads.some(matches)).toBe(true);
  }
  expect(downloads.every(file => file.suggestedFilename().endsWith(".pdf"))).toBe(true);
});
