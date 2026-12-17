import { expect, type Download } from "@playwright/test";
import { test } from "./fixtures/isolatedBackend";
import { createEmployeeAccount, loginWithCredentials } from "./helpers";

test("manager profiles download Excel and separate PDFs for persisted schedules", async ({ page, browserName }) => {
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
  const prepared = [first, second].map(id => page.waitForResponse(
    response => new URL(response.url()).pathname === `${root}/${id}/export/pdf`,
  ));
  await containerPdf.click();
  const dialog = page.getByRole("dialog", { name: "PDF export" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAccessibleDescription("PDF export test · 2 documents");
  await expect(dialog.getByRole("listitem")).toHaveCount(2);
  await expect(dialog.getByRole("heading", { name: "First schedule (12/2026)" })).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "Second schedule (12/2026)" })).toBeVisible();
  for (const response of await Promise.all(prepared)) {
    expect(response.ok()).toBe(true);
    expect(await response.finished()).toBeNull();
  }
  await expect(dialog.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "2");
  await expect(dialog.getByText("Ready to download", { exact: false })).toBeVisible();
  expect(downloads).toHaveLength(0);

  const pdfName = (id: number) => new RegExp("^GF3_Graph_" + id + "_.+\\.pdf$");
  const individual = page.waitForEvent("download");
  await dialog.getByRole("button", { name: "Download PDF · First schedule" }).click();
  expect((await individual).suggestedFilename()).toMatch(pdfName(first));
  const bulkAttempts = await page.evaluateHandle(() => {
    const filenames: string[] = [];
    document.addEventListener("click", event => {
      if (event.target instanceof HTMLAnchorElement && event.target.download) {
        filenames.push(event.target.download);
      }
    }, { capture: true });
    return filenames;
  });
  const expectedNames = [first, second].map(id => expect.stringMatching(pdfName(id)));
  await dialog.getByRole("button", { name: "Download all (2)" }).click();
  expect(await bulkAttempts.jsonValue()).toEqual(expectedNames);
  await bulkAttempts.dispose();
  await expect(dialog.getByText("If your browser blocks multiple downloads, allow them or download each PDF individually.")).toBeVisible();

  if (browserName === "webkit") {
    // WebKit can accept only one file from the click. Both files must remain available.
    await expect.poll(() => downloads.length).toBeGreaterThanOrEqual(2);
    for (const [id, label] of [[first, "First schedule"], [second, "Second schedule"]] as const) {
      if (downloads.slice(1).some(download => pdfName(id).test(download.suggestedFilename()))) continue;
      const fallback = page.waitForEvent("download", download => pdfName(id).test(download.suggestedFilename()));
      await dialog.getByRole("button", { name: "Download PDF · " + label }).click();
      expect((await fallback).suggestedFilename()).toMatch(pdfName(id));
    }
  } else {
    await expect.poll(() => downloads.length).toBe(3);
  }
  expect(downloads.slice(1).map(download => download.suggestedFilename())).toEqual(expect.arrayContaining(expectedNames));

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(containerPdf).toBeFocused();
  const containerExcel = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export to Excel" }).click();
  expect((await containerExcel).suggestedFilename()).toMatch(/\.xlsx$/);
});
