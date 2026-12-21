import { mockManagerPresence } from "./fixtures/managerPresence";
import { captureDemoScreenshots } from "./fixtures/visualEvidence";
import { expect, test, type Page } from "@playwright/test";
import { createEmployeeAccount, dismissEmployeeInstallPrompt, loginAsManager, loginWithCredentials } from "./helpers";
import { test as isolatedTest } from "./fixtures/isolatedBackend";
import pl from "../src/shared/i18n/pl.json" with { type: "json" };
import uk from "../src/shared/i18n/uk.json" with { type: "json" };

const correctionComment = "Zażółć 🌙\nДругий рядок <strong>literal</strong> " + "W".repeat(70);
const commentLabels = {
  en: { detail: "Comment", input: "Comment (optional)" },
  pl: { detail: "Komentarz", input: "Komentarz (opcjonalnie)" },
  uk: { detail: "Коментар", input: "Коментар (необов’язково)" },
};

async function correctionFixture(page: Page, language: string, includeScheduleActivity = false, lockPending = false,
  demo?: { month: number; shopName: string },
) {
  await page.addInitScript(() => {
    localStorage.setItem("gf3.auth.access-token", "correction-ui-test");
    sessionStorage.setItem("gf3.pwa.install.dismissed", "1");
  });
  const graph = { id: 3, containerId: 1, shopId: 4, name: "Schedule", note: "", year: 2026, month: demo?.month ?? 10,
    lockedCells: lockPending ? [{ employeeId: 2, dayOfMonth: 21 }] : [],
    publicationStatus: "public", allowSwap: true, peoplePerShift: 1, shift1Time: "15:00 - 22:00", shift2Time: "08:00 - 14:00",
    maxHoursPerEmpMonth: 160, maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10 };
  const requests = Array.from({ length: 25 }, (_, index) => ({
    id: index + 1, containerId: 1, scheduleId: 3, scheduleSlotId: 1, isDayOffRequest: false,
    employeeId: 2, employeeName: index === 0 ? "Oleh Protsun" : index === 1 ? "Oleh Protsun With A Very Long Surname" : `Employee ${index}`,
    scheduleName: index === 1 ? "Long schedule name with multiple words" : "F35", shopName: "Central",
    year: 2026, month: 10, dayOfMonth: 21, originalFromTime: "15:00", originalToTime: "22:00",
    requestedFromTime: "14:00", requestedToTime: "22:00", createdAtUtc: "2026-10-21T12:26:00Z",
    status: index < 2 ? "pending" : index % 2 ? "approved" : "rejected", reviewedByManagerName: "Ada Manager",
    comment: index === 0 || index === 2 ? correctionComment : null,
  }));
  const pickup = { id: 4, kind: "claim", status: "pending", employeeId: 2, employeeName: "Pickup Worker",
    fromEmployeeName: "Swap Giver", toEmployeeName: "Pickup Worker", scheduleId: 3, scheduleSlotId: 1,
    scheduleName: "Schedule", shopName: "Central", year: 2026, month: 10, dayOfMonth: 21,
    fromTime: "15:00", toTime: "22:00", createdAtUtc: "2026-10-21T12:26:00Z", isStale: false };
  const accepted = { ...pickup, id: 6, status: "accepted", acceptedAtUtc: "2026-10-21T14:00:00Z",
    fromEmployeeId: 2, acceptedByEmployeeId: 3, acceptedByEmployeeName: "Swap Receiver",
    visibility: "public", isManagerCreated: false, shiftHours: 7,
    beforeSnapshot: { rows: [{ employeeId: 2, employeeName: "Swap Giver", kind: "employee", dayValues: { 21: "15:00 - 22:00" } }] },
    afterSnapshot: { rows: [{ employeeId: 3, employeeName: "Swap Receiver", kind: "employee", dayValues: { 21: "15:00 - 22:00" } }] },
  };
  const open = { ...accepted, id: 7, status: "open", isManagerCreated: true, manualColumnId: 1 };
  const nonManual = { ...open, id: 8, manualColumnId: null };
  const activityRequests: string[] = [];
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (!path.startsWith("/api/")) return route.continue();
    let body: unknown = [];
    if (path === "/api/auth/session") body = { role: "manager", workspaceMode: "pc", managerId: 1, displayName: "Manager", isSystemManager: true };
    else if (path === "/api/account-language") body = { language };
    else if (path === "/api/containers/1") body = { id: 1, name: "Container" };
    else if (path === "/api/containers/1/graphs") body = [graph];
    else if (path === "/api/containers/1/graphs/3") body = graph;
    else if (path === "/api/containers/1/graphs/3/employees") body = [{ id: 1, scheduleId: 3, employeeId: 2, displayOrder: 0 }];
    else if (path === "/api/containers/1/graphs/3/slots") body = [{ id: 1, scheduleId: 3, employeeId: 2, dayOfMonth: 21, slotNo: 1, fromTime: "15:00", toTime: "22:00", status: "ASSIGNED" }];
    else if (path === "/api/containers/1/graphs/3/shift-corrections") body = lockPending
      ? [{ ...requests[0], isCellLocked: true }] : requests;
    else if (path === "/api/containers/1/graphs/3/shift-swap-approvals") body = includeScheduleActivity ? [pickup] : [];
    else if (path === "/api/containers/1/graphs/3/shift-swap-approvals/4/reject") {
      pickup.status = "rejected";
      body = pickup;
    }
    else if (path === "/api/containers/1/graphs/3/shift-swaps") body = includeScheduleActivity ? [accepted, open, nonManual] : [];
    else if (path.endsWith("/highlight-setting") || path.endsWith("/manual-highlight-setting")) body = { highlightColor: "#BBF7D0" };
    else if (path === "/api/manager-shift-correction-settings") body = { highlightColor: "#FDE68A" };
    else if (path === "/api/employees") body = [demo ? { id: 2, firstName: "Marta", lastName: "Kowalska" }
      : { id: 2, firstName: "Oleh", lastName: "Protsun" }];
    else if (path === "/api/shops") body = [{ id: 4, name: demo?.shopName ?? "Central" }];
    else if (path.includes("notepad")) body = { notes: [], state: { isExpanded: false, isPinned: false, height: 700 } };
    if (/\/graphs\/\d+\/(shift-corrections|shift-swap-approvals|shift-swaps)/.test(path)) activityRequests.push(path);
    await route.fulfill({ json: body });
  });
  await mockManagerPresence(page, 1);
  return activityRequests;
}

async function showScheduleActivity(page: Page) {
  const collapse = page.getByRole("button", { name: "Collapse sidebar", exact: true });
  if (await collapse.isVisible()) {
    await collapse.press("Enter");
  }
  const publication = page.getByRole("button", { name: "Expand Publication", exact: true });
  await publication.press("Enter");
  const trigger = page.getByRole("button", { name: "Open details", exact: true });
  await trigger.press("Enter");
  const activity = page.getByRole("dialog", { name: "Schedule Activity", exact: true });
  await expect(activity).toBeVisible();
  return { trigger, activity };
}

test("manager cannot edit or decide a locked pending correction in the cell or Activity", { tag: "@manager-pc-only" }, async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await correctionFixture(page, "en", false, true);
  const api = "/api/containers/1/graphs/3";
  const writes: string[] = [];
  page.on("request", request => {
    if (new URL(request.url()).pathname.startsWith(api + "/shift-corrections") && request.method() !== "GET")
      writes.push(request.method());
  });
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === api + "/shift-corrections" && r.request().method() === "GET"),
    page.goto("/container/1/graphs/3/edit"),
  ]);
  expect(response.status()).toBe(200);
  expect(await response.json()).toMatchObject([{ id: 1, employeeId: 2, dayOfMonth: 21, status: "pending", isCellLocked: true }]);
  const combined = page.getByRole("button", { name: /Locked cell Pending correction .*day 21/ });
  await expect(combined).toBeVisible();
  await combined.dblclick();
  await combined.press("F2");
  await expect(page.getByRole("textbox", { name: /day 21$/ })).toHaveCount(0);
  await expect(page.getByRole("dialog", { name: "Review request" })).toHaveCount(0);
  const { activity } = await showScheduleActivity(page);
  // Wait for this modal to finish taking focus before handing Enter to its keyboard tab.
  await expect(activity.getByRole("button", { name: "Close", exact: true })).toBeFocused();
  const tab = activity.getByRole("tab", { name: /Shift Corrections/ });
  await tab.focus();
  await expect(tab).toBeFocused();
  await tab.press("Enter");
  await expect(tab).toHaveAttribute("aria-selected", "true");
  const row = activity.getByRole("region", { name: "Activity list" }).locator('[data-activity-key="correction:1"]');
  await row.press("Enter");
  await expect(row).toHaveAttribute("aria-pressed", "true");
  const detail = activity.getByRole("region", { name: "Activity details" });
  await expect(detail.getByText("Unlock the affected schedule cells first.")).toBeVisible();
  await expect(detail.getByRole("button", { name: "Approve" })).toBeDisabled();
  await expect(detail.getByRole("button", { name: "Reject" })).toBeDisabled();
  expect(writes).toEqual([]);
});

test("manager opens an approved correction from its cell and hides it on edit", { tag: "@manager-pc-only" }, async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await correctionFixture(page, "en");
  const approved = {
    id: 21, containerId: 1, scheduleId: 3, scheduleSlotId: 1, isDayOffRequest: false, requestType: "adjustShift",
    employeeId: 2, employeeName: "Oleh Protsun", scheduleName: "Schedule", shopName: "Central",
    year: 2026, month: 10, dayOfMonth: 21, originalFromTime: "16:00", originalToTime: "22:00",
    requestedFromTime: "15:00", requestedToTime: "22:00", createdAtUtc: "2026-10-21T12:26:00Z",
    reviewedAtUtc: "2026-10-21T13:26:00Z", status: "approved", reviewedByManagerName: "Ada Manager",
    activeGraphCellValue: "15:00 - 22:00", comment: "Correct record",
  };
  await page.route("**/api/containers/1/graphs/3/shift-corrections", route => route.fulfill({ json: [
    { ...approved, id: 22, activeGraphCellValue: null, comment: "Earlier record" }, approved,
  ] }));
  await page.goto("/container/1/graphs/3/edit");
  const marker = page.getByRole("button", { name: "Correction approved", exact: true });
  await marker.scrollIntoViewIfNeeded();
  await expect(marker).toBeInViewport();
  await marker.click();
  const popover = page.getByRole("dialog", { name: "Correction approved" });
  await expect(popover).toContainText("16:00 – 22:00 → 15:00 – 22:00");
  await popover.getByRole("button", { name: "Details" }).click();
  const activity = page.getByRole("dialog", { name: "Schedule Activity" });
  await expect(activity.getByRole("region", { name: "Activity details" })).toContainText("Correct record");
  await expect(activity.locator('[data-activity-key="correction:21"]')).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await expect(marker).toBeFocused();
  await page.getByRole("button", { name: /day 21$/ }).first().dblclick();
  const input = page.getByRole("textbox", { name: /day 21$/ }).first();
  await input.fill("14:00 - 22:00");
  await expect(marker).toHaveCount(0);
  await input.press("Escape");
  await expect(marker).toBeVisible();
});

test("employee requests removal of a workday and sees it when the schedule editor approves", async ({ page, isMobile }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await correctionFixture(page, "en");
  await page.addInitScript(() => sessionStorage.setItem("gf3.pwa.install.dismissed", "1"));
  let manager = false;
  let posted = false;
  let highlightColor = "#FDE68A";
  await page.route("**/api/manager-shift-correction-settings", route => {
    if (route.request().method() === "PUT") highlightColor = route.request().postDataJSON().highlightColor;
    return route.fulfill({ json: { highlightColor } });
  });
  const originalShifts = [{ slotId: 51, fromTime: "08:00", toTime: "12:00" }, { slotId: 52, fromTime: "15:00", toTime: "19:00" }];
  const request = { id: 85, containerId: 1, scheduleId: 3, scheduleSlotId: null, requestType: "removeShift", isDayOffRequest: false,
    originalShifts, employeeId: 2, employeeName: "Fixture Worker", scheduleName: "Schedule", shopName: "Central",
    year: 2026, month: 10, dayOfMonth: 21, originalFromTime: null, originalToTime: null, requestedFromTime: null, requestedToTime: null,
    createdAtUtc: "2026-10-20T14:00:00Z", status: "pending", comment: "Fixture reason", reviewedAtUtc: null as string | null };
  await page.route("**/api/auth/session", route => manager ? route.fallback() : route.fulfill({ json: {
    role: "employee", employeeId: 2, userName: "fixture-worker", displayName: "Fixture Worker",
  } }));
  const candidate = () => ({
    id: 3, containerId: 1, shopId: 4, name: "Schedule", shopName: "Central", year: 2026, month: 10, publicationStatus: "public",
    employees: [{ id: 1, employeeId: 2, displayName: "Fixture Worker", displayOrder: 0 }],
    approvedCorrectionDays: request.status === "approved" ? [21] : [],
    cellStatuses: request.status === "approved" ? [{
      dayOfMonth: 21, rowId: 2, rowLabel: "Fixture Worker", kinds: ["swapCompleted", "correctionApproved"],
    }] : [],
    slots: request.status === "approved" ? [] : originalShifts.map((shift, index) => ({ id: shift.slotId, employeeId: 2, slotNo: index + 1, dayOfMonth: 21,
      fromTime: shift.fromTime, toTime: shift.toTime, status: "ASSIGNED" })),
  });
  await page.route("**/api/employee-schedules", route => route.fulfill({ json: [candidate()] }));
  await page.route("**/api/employee-shift-corrections/schedules", route => route.fulfill({ json: [candidate()] }));
  await page.route("**/api/employee-shift-corrections", route => {
    if (route.request().method() !== "POST") return route.fulfill({ json: posted ? [request] : [] });
    expect(route.request().postDataJSON()).toEqual({ scheduleId: 3, requestType: "removeShift", dayOfMonth: 21, comment: "Fixture reason" });
    posted = true;
    return route.fulfill({ status: 201, json: request });
  });
  await page.route("**/api/containers/1/graphs/3/shift-corrections", route => route.fulfill({ json: posted ? [request] : [] }));
  await page.route("**/api/containers/1/graphs/3/shift-corrections/85/approve", route => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ highlightColor: "#AABBCC" });
    request.status = "approved";
    request.reviewedAtUtc = new Date().toISOString();
    return route.fulfill({ json: request });
  });

  await page.goto("/schedule");
  await dismissEmployeeInstallPrompt(page);
  await page.getByRole("button", { name: "Request a shift correction" }).click();
  const wizard = page.getByRole("dialog", { name: "Request a shift change" });
  const next = wizard.getByRole("button", { name: "Continue", exact: true });
  await wizard.getByRole("button", { name: /^Schedule/ }).click();
  await next.click();
  await wizard.getByRole("radio", { name: /08:00 – 12:00/ }).click();
  await next.click();
  await wizard.getByRole("button", { name: /Request day off/ }).click();
  await next.click();
  await wizard.getByRole("textbox", { name: "Comment (optional)" }).fill("Fixture reason");
  await next.click();
  await expect(wizard.getByText("Duration change · −8h")).toBeVisible();
  const sendRequest = wizard.getByRole("button", { name: "Send request" });
  if (isMobile) await sendRequest.tap();
  else await sendRequest.click();
  await expect(wizard.getByText("Pending approval")).toBeVisible();

  manager = true;
  await page.goto("/container/1/graphs/3/edit");
  const { activity } = await showScheduleActivity(page);
  await activity.getByRole("tab", { name: /Shift Corrections/ }).press("Enter");
  const list = activity.getByRole("region", { name: "Activity list" });
  await list.getByRole("button", { name: /Fixture Worker/ }).click();
  await activity.getByRole("button", { name: "Highlight colors" }).click();
  await activity.getByRole("button", { name: "Approved corrections" }).click();
  await activity.getByRole("button", { name: "Custom HEX" }).click();
  const colorDialog = page.getByRole("dialog", { name: "Choose approval color" });
  await colorDialog.getByRole("textbox", { name: "Approval highlight hex color" }).fill("#AABBCC");
  await colorDialog.getByRole("button", { name: "Use color" }).click();
  expect(highlightColor).toBe("#FDE68A");
  await activity.getByRole("button", { name: "Done" }).click();
  await expect.poll(() => highlightColor).toBe("#AABBCC");
  await expect(activity.getByRole("button", { name: "Done" })).toHaveCount(0);
  await activity.getByRole("button", { name: "Close", exact: true }).click();
  const openDetails = page.getByRole("button", { name: "Open details" });
  await openDetails.press("Enter");
  await activity.getByRole("button", { name: "Highlight colors" }).click();
  await activity.getByRole("button", { name: "Approved corrections" }).click();
  await activity.getByRole("button", { name: "Custom HEX" }).click();
  await expect(colorDialog.getByRole("textbox", { name: "Approval highlight hex color" })).toHaveValue("#AABBCC");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  const detail = activity.getByRole("region", { name: "Activity details" });
  await expect(detail.getByText("Day off requested", { exact: true })).toBeVisible();
  await detail.getByRole("button", { name: "Approve", exact: true }).click();
  await expect.poll(() => request.status).toBe("approved");
  await expect(activity.getByText("Approved", { exact: true }).first()).toBeVisible();

  const employeePage = await page.context().newPage();
  await employeePage.emulateMedia({ reducedMotion: "reduce" });
  await correctionFixture(employeePage, "en");
  await employeePage.route("**/api/auth/session", route => route.fulfill({ json: {
    role: "employee", employeeId: 2, userName: "fixture-worker", displayName: "Fixture Worker",
  } }));
  await employeePage.route("**/api/employee-schedules", route => route.fulfill({ json: [candidate()] }));
  await employeePage.goto("/schedule");
  const marker = employeePage.getByRole("button", { name: /Correction approved/ });
  const popup = employeePage.getByRole("status").filter({ hasText: "A manager approved a correction for this day" });
  const cell = employeePage.locator('td[data-cell-adornment-count="2"]');
  await cell.click({ position: { x: 4, y: 4 } });
  await expect(popup.getByRole("listitem")).toHaveText([
    /Correction approved/, /Swap completed/,
  ]);
  await employeePage.keyboard.press("Escape");
  await expect(popup).toHaveCount(0);
  await marker.locator('[aria-hidden="true"]').first().click();
  await expect(popup).toBeVisible();
  await employeePage.keyboard.press("Escape");
  await marker.press("Enter");
  await expect(popup).toBeVisible();
  await employeePage.keyboard.press("Escape");
  await employeePage.getByRole("button", { name: "Show daily schedule view" }).press("Enter");
  await employeePage.getByRole("tab", { name: /\b21, day off/ }).press("Enter");
  await expect(marker.locator("xpath=ancestor::article")).toContainText("Day off");
  await marker.press("Enter");
  await expect(popup).toBeVisible();
});

for (const source of ["Home", "the schedule editor"] as const) {
isolatedTest("an unenrolled employee joins a public schedule only when " + source + " approves the addition", { tag: source === "the schedule editor" ? "@manager-pc-only" : [] }, async ({ page, browser, isolatedBackend, isMobile }, testInfo) => {
  isolatedTest.skip(source === "Home" && isMobile, "Manager PC review");
  isolatedTest.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  const worker = await createEmployeeAccount(page.request, "correction-catalog");
  const headers = { Authorization: "Bearer " + worker.managerAccessToken };
  const create = async (url: string, data: object) => {
    const response = await page.request.post(url, { headers, data });
    expect(response.ok(), url + ": " + await response.text()).toBe(true);
    return response.json();
  };
  const { id: containerId } = await create("/api/containers", { name: "Catalog container" });
  const { id: shopId } = await create("/api/shops", { name: "Catalog shop", address: "Test address" });
  const otherManager = { userName: "correction-lock-manager", displayName: "Correction lock manager", password: "824681" };
  await create("/api/manager-profile/managers", otherManager);
  const root = "/api/containers/" + containerId + "/graphs";
  const { id: graphId } = await create(root, {
    year: 2026, month: 12, name: "Catalog schedule", shopId, publicationStatus: "public", allowSwap: true,
    peoplePerShift: 1, shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00",
    maxHoursPerEmpMonth: 160, maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10,
  });
  const roster = async () => (await page.request.get(root + "/" + graphId + "/employees", { headers })).json();
  const workerContext = await browser.newContext({ baseURL: isolatedBackend.url });
  try {
    const employee = await workerContext.newPage();
    await loginWithCredentials(employee, worker.username, worker.password);
    await employee.goto("/schedule");
    await expect(employee.getByText("No published schedules assigned to you")).toBeVisible();
    await employee.getByRole("button", { name: "Request a shift correction" }).click();
    const wizard = employee.getByRole("dialog", { name: "Request a shift change" });
    const next = wizard.getByRole("button", { name: "Continue", exact: true });
    await wizard.getByRole("button", { name: /^Catalog schedule/ }).click();
    await next.click();
    const day = wizard.getByRole("radio", { name: /^Saturday,? 12 December 2026 Day off/ });
    await expect(day).toBeVisible();
    await day.click();
    await next.click();
    await wizard.getByLabel("Start time", { exact: true }).fill("08:00");
    await wizard.getByLabel("End time", { exact: true }).fill("12:00");
    await next.click();
    await wizard.getByRole("textbox", { name: "Comment (optional)" }).fill("Catalog approval fixture");
    await next.click();
    await wizard.getByRole("button", { name: "Send request" }).click();
    await expect(wizard.getByText("Pending approval")).toBeVisible();
    expect(await roster()).toEqual([]);
    if (source === "the schedule editor") {
      const employeeToken = await employee.evaluate(() => localStorage.getItem("gf3.auth.access-token"));
      const second = await employee.request.post("/api/employee-shift-corrections", {
        headers: { Authorization: "Bearer " + employeeToken },
        data: { scheduleId: graphId, dayOfMonth: 14, requestedFromTime: "08:00", requestedToTime: "12:00", comment: "Second correction" },
      });
      expect(second.ok(), await second.text()).toBe(true);
    }
    await employee.reload();
    await expect(employee.getByText("No published schedules assigned to you")).toBeVisible();

    await loginAsManager(page);
    const review = page.getByRole("dialog", { name: "Review request" });
    if (source === "the schedule editor") {
      const editorUrl = root.replace("/api/containers/", "/container/") + "/" + graphId + "/edit";
      const other = await browser.newContext({ baseURL: isolatedBackend.url });
      try {
        const foreign = await other.newPage();
        await loginWithCredentials(foreign, otherManager.userName, otherManager.password);
        // Finish the other manager's sign-in and locale reload before the editor subscribes.
        // Presence reconnects otherwise refetch the whole graph during the save window.
        await page.goto(editorUrl);
        const pending = page.getByRole("button", { name: /^Review request .* day 12 / });
        await expect(pending).toBeVisible();
        const cell = pending.locator("xpath=ancestor::td[1]");
        const marker = cell.getByRole("button", { name: "Review request", exact: true });
        await expect(marker).toBeVisible();
        // The clock moved to a sibling badge rendered through a CSS mask.
        expect(await marker.evaluate(element => {
          const icon = getComputedStyle(element, "::before");
          return ["mask-image", "-webkit-mask-image"].some(property => icon.getPropertyValue(property).includes("url("));
        })).toBe(true);
        const screenshot = testInfo.outputPath("pending-correction-cell.png");
        await cell.screenshot({ path: screenshot });
        await testInfo.attach("pending-correction-cell", { path: screenshot, contentType: "image/png" });
        await pending.press("Enter");
        await expect(review.getByText("Catalog approval fixture")).toBeVisible();
        await expect(review.getByRole("button", { name: "Go to schedule" })).toHaveCount(0);
        await review.getByRole("button", { name: "Close", exact: true }).click();
        await expect(pending).toBeFocused();
        await foreign.goto(editorUrl);
        await expect(foreign.getByText(/currently being edited by/i)).toBeVisible();
      } finally {
        await other.close();
      }
      const { activity } = await showScheduleActivity(page);
      await activity.getByRole("tab", { name: /^Shift Corrections/ }).click();
      await activity.getByRole("button", { name: "Highlight colors", exact: true }).click();
      const palette = activity.getByRole("region", { name: "Highlight colors" });
      await palette.getByRole("button", { name: "Approved corrections" }).click();
      await palette.getByRole("button", { name: "Custom HEX" }).click();
      const colors = page.getByRole("dialog", { name: "Choose approval color" });
      await colors.getByRole("button", { name: "Soft blue" }).click();
      await colors.getByRole("button", { name: "Use color" }).click();
      const settingSaved = page.waitForResponse(response => response.url().endsWith("/api/manager-shift-correction-settings") &&
        response.request().method() === "PUT" && response.ok());
      await palette.getByRole("button", { name: "Done", exact: true }).click();
      await settingSaved;
      await expect(palette).toBeHidden();
      await page.keyboard.press("Escape");
      await expect(activity).toHaveCount(0);

      await pending.click();
      await expect(review.getByRole("button", { name: "Approve", exact: true })).toBeEnabled();
      await review.getByRole("button", { name: "Approve", exact: true }).click();
      await expect(review.getByText("Approved", { exact: true })).toBeVisible();
      await review.getByRole("button", { name: "Close", exact: true }).click();
      await expect(pending).toHaveCount(0);
      const approvedCell = (day: number) => page.getByRole("button", { name: new RegExp(" day " + day + "$") })
        .filter({ hasText: "08:00 - 12:00" }).locator("xpath=ancestor::td");
      await expect(approvedCell(12)).toHaveCSS("background-color", "rgb(219, 234, 254)");

      const second = page.getByRole("button", { name: /^Review request .* day 14 / });
      await second.click();
      await expect(review.getByText("Second correction")).toBeVisible();
      const approveAgain = review.getByRole("button", { name: "Approve", exact: true });
      await expect(approveAgain).toBeEnabled();
      await approveAgain.click();
      await expect(review.getByText("Approved", { exact: true })).toBeVisible();
      await review.getByRole("button", { name: "Close", exact: true }).click();
      await expect(approvedCell(14)).toHaveCSS("background-color", "rgb(219, 234, 254)");
      expect(await roster()).toEqual([expect.objectContaining({ employeeId: worker.id })]);

      await page.getByRole("button", { name: / day 13$/ }).dblclick();
      const neighbor = page.getByRole("textbox", { name: / day 13$/ });
      await neighbor.fill("08:00 - 12:00");
      await neighbor.press("Enter");
      await page.getByRole("button", { name: "Save", exact: true }).click();
      // Verify the exact authenticated read-back used by the save, without a redundant test GET.
      // The isolated app uses the stock rate limiter and can reject a second read at this point.
      const slotsPath = root + "/" + graphId + "/slots";
      const stored = page.waitForResponse(async response => response.ok() && response.request().method() === "GET" &&
        new URL(response.url()).pathname === slotsPath &&
        (await response.json()).some((slot: { employeeId: number; dayOfMonth: number }) =>
          slot.employeeId === worker.id && slot.dayOfMonth === 13));
      await page.getByRole("dialog", { name: "Save schedule" }).getByRole("button", { name: "Save", exact: true }).click();
      await expect(page).not.toHaveURL(editorUrl);
      const slots = await (await stored).json();
      expect(slots.filter((slot: { employeeId: number }) => slot.employeeId === worker.id)).toEqual([
        expect.objectContaining({ dayOfMonth: 12, fromTime: "08:00", toTime: "12:00" }),
        expect.objectContaining({ dayOfMonth: 13, fromTime: "08:00", toTime: "12:00" }),
        expect.objectContaining({ dayOfMonth: 14, fromTime: "08:00", toTime: "12:00" }),
      ]);
      return;
    }
    await page.goto("/");
    await page.getByRole("tab", { name: /Requires Approval/ }).click();
    const lockingContext = await browser.newContext({ baseURL: isolatedBackend.url, viewport: { width: 1440, height: 900 } });
    try {
      const lockingPage = await lockingContext.newPage();
      await loginWithCredentials(lockingPage, otherManager.userName, otherManager.password);
      await lockingPage.goto("/container/" + containerId + "/graphs/" + graphId + "/edit");
      await expect(lockingPage.getByRole("button", { name: "Add manual column on the left" })).toBeVisible({ timeout: 20_000 });
      await page.getByRole("tabpanel").getByRole("button", { name: /requested a day-off correction/ }).click();
      await page.getByRole("menuitem", { name: "Fast approve" }).click();
      await expect(review.getByText("Catalog approval fixture")).toBeVisible();
      await expect(review.getByText(/currently being edited by Correction lock manager/i)).toBeVisible();
      await expect(review.getByRole("button", { name: "Approve", exact: true })).toBeDisabled();
      expect(await roster()).toEqual([]);
    } finally {
      await lockingContext.close();
    }
    await expect(review.getByRole("button", { name: "Approve", exact: true })).toBeEnabled({ timeout: 15_000 });
    await review.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(review.getByText("Approved", { exact: true })).toBeVisible();
    await expect(page.getByRole("tabpanel").getByText("No outstanding approvals.")).toBeVisible();
    expect(await roster()).toEqual([expect.objectContaining({ employeeId: worker.id })]);
    await employee.reload();
    await expect(employee.getByRole("button", { name: /Current schedule: Catalog schedule/ })).toBeVisible();
    await expect(employee.getByRole("button", { name: "Correction approved" })).toBeVisible();
  } finally {
    await workerContext.close();
  }
});
}

for (const language of ["en", "pl"] as const) {
  test(`Schedule Activity shows the date-group timeline and correction detail from Publication in ${language}`, { tag: "@manager-pc-only" }, async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1914, height: 973 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.clock.setFixedTime(new Date("2026-12-17T14:00:00Z"));
    await correctionFixture(page, language, false, false, { month: 12, shopName: "F35" });
    const polish = language === "pl";
    const label = (key: keyof typeof pl) => polish ? pl[key] : key;
    const commentText = polish ? "Proszę o przesunięcie zmiany o godzinę." : "Could I move my shift by one hour?";
    const pending = {
      id: 31, containerId: 1, scheduleId: 3, scheduleSlotId: 1, isDayOffRequest: false, requestType: "adjustShift",
      employeeId: 2, employeeName: "Marta Kowalska", scheduleName: "Schedule", shopName: "F35",
      year: 2026, month: 12, dayOfMonth: 18, originalFromTime: "09:00", originalToTime: "15:00",
      requestedFromTime: "10:00", requestedToTime: "16:00", createdAtUtc: "2026-12-17T13:32:00Z",
      status: "pending", comment: commentText,
    };
    await page.route("**/api/containers/1/graphs/3/shift-corrections", route => route.fulfill({ json: [
      { ...pending, id: 35, employeeName: "Jan Wójcik", status: "approved", reviewedAtUtc: "2026-12-15T10:20:00Z" },
      { ...pending, id: 33, employeeName: "Ola Wiśniewska", createdAtUtc: "2026-12-16T17:05:00Z" },
      { ...pending, id: 34, employeeName: "Piotr Zieliński", status: "rejected", reviewedAtUtc: "2026-12-16T09:10:00Z" },
      { ...pending, id: 32, employeeName: "Tomasz Mazur", status: "approved", reviewedAtUtc: "2026-12-17T09:15:00Z" },
      pending,
    ] }));
    await page.goto("/container/1/graphs/3/edit");
    const collapse = page.getByRole("button", { name: label("Collapse sidebar"), exact: true });
    if (await collapse.isVisible()) await collapse.press("Enter");
    await page.getByRole("button", { name: polish ? "Rozwiń Publikacja" : "Expand Publication", exact: true }).press("Enter");
    await page.getByRole("button", { name: label("Open details"), exact: true }).press("Enter");
    const activity = page.getByRole("dialog", { name: label("Schedule Activity") });
    const list = activity.getByRole("region", { name: label("Activity list") });
    const detail = activity.getByRole("region", { name: label("Activity details") });
    await expect(activity.getByText(polish ? "F35 · Grudzień 2026" : "F35 · December 2026")).toBeVisible();
    await expect(list.getByRole("heading", { name: new RegExp(label("Today")) })).toBeVisible();
    await expect(list.getByRole("heading", { name: new RegExp(label("Yesterday")) })).toBeVisible();
    await expect(list.getByRole("heading", { name: polish ? "15 gru 2026" : "15 Dec 2026", exact: true })).toBeVisible();
    const first = list.getByRole("button", { name: /Marta Kowalska.*14:32/ });
    await expect(first).toHaveAttribute("aria-pressed", "true");
    await expect(detail.locator("time")).toHaveText(polish ? "17 gru 2026 · 14:32" : "17 Dec 2026 · 14:32");
    await expect(detail.getByText(polish ? /Piątek.*18 grudnia/ : /Friday.*18 December/)).toBeVisible();
    for (const period of ["09:00 – 15:00", "10:00 – 16:00"]) {
      const shift = detail.getByText(period, { exact: true });
      await expect(shift).toBeVisible();
      const geometry = await shift.evaluate(element => {
        const range = document.createRange();
        range.selectNodeContents(element);
        const rects = Array.from(range.getClientRects()).filter(rect => rect.width > 0 && rect.height > 0);
        const bounds = element.getBoundingClientRect();
        return {
          centers: rects.map(rect => rect.top + rect.height / 2),
          lineHeight: Number.parseFloat(getComputedStyle(element).lineHeight),
          overflow: Math.max(0, ...rects.map(rect => Math.max(bounds.left - rect.left, rect.right - bounds.right))),
        };
      });
      // A fallback font may produce multiple inline fragments on the same line.
      expect(geometry.centers, `${period} must contain visible text`).not.toHaveLength(0);
      expect(Math.max(...geometry.centers) - Math.min(...geometry.centers), `${period} must not wrap`).toBeLessThan(geometry.lineHeight / 2);
      expect(geometry.overflow, `${period} must fit in the comparison card`).toBeLessThanOrEqual(1);
    }
    await expect(detail.getByText(polish ? "6 godz." : "6h", { exact: true })).toHaveCount(2);
    const comment = await detail.getByText(commentText, { exact: true }).boundingBox();
    const controls = await detail.getByRole("button", { name: label("Approve") }).boundingBox();
    const modal = await activity.boundingBox();
    expect(comment).not.toBeNull();
    expect(controls).not.toBeNull();
    expect(controls!.y - comment!.y - comment!.height).toBeLessThan(80);
    expect(modal?.width).toBeCloseTo(1020, 0);
    expect(modal?.height).toBeCloseTo(740, 0);
    expect(await detail.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    expect(await list.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    if (!polish) await page.screenshot({ path: testInfo.outputPath("GF3-Schedule-Activity-1020x740.png"), animations: "disabled" });
    await first.press("ArrowDown");
    await page.keyboard.press("Enter");
    await expect(detail.locator("time")).toHaveText(polish ? "17 gru 2026 · 10:15" : "17 Dec 2026 · 10:15");
    await expect(detail.getByRole("button", { name: label("Approve") })).toHaveCount(0);
  });
}

test("Schedule Activity preserves live Publication counts, scroll and overlay layering", async ({ page }, testInfo) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1366, height: 768 });
  await correctionFixture(page, "en", true);
  await page.goto("/container/1/graphs/3/edit");
  await expect(page.getByRole("button", { name: "Expand Publication" })).toBeVisible({ timeout: 20_000 });
  expect(await page.getByRole("button", { name: /^Expand (Manual shifts|Shift Corrections)$/ }).count()).toBe(0);
  for (const label of ["Schedule Details", "Employees", "Bind Information"])
    await expect(page.getByRole("button", { name: `Expand ${label}`, exact: true })).toBeVisible();
  const { trigger, activity } = await showScheduleActivity(page);
  const publication = trigger.locator("xpath=ancestor::section[1]");
  await expect(publication).toContainText("Publication (3)");
  await expect(publication.getByRole("radio", { name: "Private", exact: true })).toBeVisible();
  await expect(publication.getByRole("radio", { name: "Public", exact: true })).toBeChecked();
  await expect(publication.getByRole("switch", { name: "Allow swap", exact: true })).toBeChecked();
  const tabs = activity.getByRole("tab");
  const list = activity.getByRole("region", { name: "Activity list" });
  const detail = activity.getByRole("region", { name: "Activity details" });
  const search = activity.getByRole("searchbox");
  await expect(tabs).toHaveText(["All28", "Shift Corrections26", "Manual shifts1", "Swap log1"]);
  const frame = list.locator("..");
  await expect(frame).not.toHaveAttribute("data-fade-start", "");
  await expect(frame).toHaveAttribute("data-fade-end", "");
  const positions = [await tabs.first().boundingBox(), await search.boundingBox(), await detail.boundingBox()];
  expect(positions[1]!.x).toBeLessThan(positions[2]!.x);
  await list.evaluate(element => { element.scrollTop = (element.scrollHeight - element.clientHeight) / 2; });
  await expect(frame).toHaveAttribute("data-fade-start", "");
  await expect(frame).toHaveAttribute("data-fade-end", "");
  await activity.screenshot({ path: testInfo.outputPath("activity-desktop-middle.png") });
  await list.evaluate(element => { element.scrollTop = element.scrollHeight; });
  await expect(frame).toHaveAttribute("data-fade-start", "");
  await expect(frame).not.toHaveAttribute("data-fade-end", "");
  await expect(list.getByRole("button", { pressed: false }).last()).toBeInViewport({ ratio: 1 });
  expect([await tabs.first().boundingBox(), await search.boundingBox(), await detail.boundingBox()]).toEqual(positions);
  await activity.screenshot({ path: testInfo.outputPath("activity-desktop-end.png") });
  await list.evaluate(element => { element.scrollTop = 0; });

  await activity.getByRole("button", { name: "All statuses" }).click();
  const menu = activity.getByRole("menu");
  await expect(menu.getByRole("menuitemradio", { name: "Approved 11" })).toBeVisible();
  await expect(menu.getByRole("menuitemradio", { name: "Accepted 1" })).toBeVisible();
  await activity.screenshot({ path: testInfo.outputPath("activity-status.png") });
  await page.keyboard.press("Escape");
  await search.fill("Swap Receiver");
  await tabs.nth(3).click();
  await expect(search).toHaveValue("Swap Receiver");
  await expect(detail.getByRole("heading", { name: "Shift transfer" })).toBeVisible();
  await activity.screenshot({ path: testInfo.outputPath("activity-transfer.png") });
  const compare = activity.getByRole("button", { name: "View swap comparison for Swap Giver" });
  await compare.click();
  const child = page.getByRole("dialog", { name: "Swap Giver to Swap Receiver", exact: true });
  await expect(child.getByRole("table")).toHaveCount(2);
  await expect.poll(() => child.evaluate(element => element.contains(document.elementFromPoint(innerWidth / 2, innerHeight / 2)))).toBe(true);
  await page.keyboard.press("Escape");
  await expect(child).toHaveCount(0);
  await search.clear();

  await activity.getByRole("button", { name: "Highlight colors" }).click();
  await activity.getByRole("button", { name: "Accepted swaps" }).click();
  await activity.screenshot({ path: testInfo.outputPath("activity-colors.png") });
  await activity.getByRole("button", { name: "Custom HEX" }).click();
  const color = page.getByRole("dialog", { name: "Choose accepted swap color" });
  await expect(color.getByRole("textbox", { name: "Accepted swap highlight hex color" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(color).toHaveCount(0);
  await expect(activity.getByRole("button", { name: "Done" })).toBeVisible();
  await page.keyboard.press("Escape");

  await tabs.nth(1).click();
  const row = list.getByRole("button", { name: /Pickup Worker/ });
  await row.click();
  await activity.screenshot({ path: testInfo.outputPath("activity-contract.png") });
  await detail.getByRole("button", { name: "Approve", exact: true }).click();
  const confirmation = page.getByRole("dialog", { name: "Approve shift transfer?" });
  await expect(confirmation).toBeVisible();
  await expect.poll(() => confirmation.evaluate(element => element.contains(document.elementFromPoint(innerWidth / 2, innerHeight / 2)))).toBe(true);
  await page.keyboard.press("Escape");
  await expect(confirmation).toHaveCount(0);
  await detail.getByRole("button", { name: "Reject", exact: true }).click();
  await expect(row).toContainText("Rejected");
  await expect(publication).toContainText("Publication (2)");

  await page.setViewportSize({ width: 390, height: 844 });
  const box = (await activity.boundingBox())!;
  expect(box.width).toBeLessThanOrEqual(359);
  expect(box.height).toBeLessThanOrEqual(813);
  expect(await activity.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
  await expect(detail).not.toBeVisible();
  await list.evaluate(element => { element.scrollTop = element.scrollHeight; });
  await expect(frame).not.toHaveAttribute("data-fade-end", "");
  const last = list.getByRole("button", { pressed: false }).last();
  await expect(last).toBeInViewport({ ratio: 1 });
  const position = await list.evaluate(element => element.scrollTop);
  await activity.screenshot({ path: testInfo.outputPath("activity-mobile-list.png") });
  await last.click();
  await expect(list).not.toBeVisible();
  await expect(detail.getByRole("button", { name: "Back" })).toBeFocused();
  await activity.screenshot({ path: testInfo.outputPath("activity-mobile-detail.png") });
  await detail.getByRole("button", { name: "Back" }).click();
  await expect.poll(() => list.evaluate(element => element.scrollTop)).toBe(position);
  await expect(list.getByRole("button", { pressed: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(activity).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

test("Schedule Activity compares cross-schedule exchanges one schedule at a time", async ({ page, browserName, isMobile }, testInfo) => {
  test.setTimeout(75_000);
  await page.setViewportSize({ width: 1694, height: 864 });
  const mobileWebKit = browserName === "webkit" && isMobile;
  await correctionFixture(page, "en");
  const snapshot = (employeeId: number, employeeName: string, day: number, period: string) =>
    ({ rows: [
      { employeeId, employeeName, kind: "employee", dayValues: { [day]: period } },
      { employeeId: 4, employeeName: "Backup", kind: "employee", dayValues: {} },
    ] });
  await page.route("**/api/containers/1/graphs/3/shift-swaps", route => route.fulfill({ json: [{
    id: 9, status: "accepted", requestKind: "exchange", scheduleId: 3, scheduleName: "F27", shopName: "Central",
    year: 2026, month: 10, dayOfMonth: 21, shiftHours: 7, fromTime: "15:00", toTime: "22:00",
    fromEmployeeId: 2, fromEmployeeName: "Alice", acceptedByEmployeeId: 3, acceptedByEmployeeName: "Bob",
    acceptedAtUtc: "2026-10-21T14:00:00Z", visibility: "private",
    beforeSnapshot: snapshot(2, "Alice (F27)", 21, "15:00 - 22:00"),
    afterSnapshot: snapshot(3, "Bob (F27)", 21, "15:00 - 22:00"),
    returnScheduleId: 35, returnScheduleName: "F35", returnShopName: "West",
    returnYear: 2026, returnMonth: 11, returnDayOfMonth: 3, returnFromTime: "09:30", returnToTime: "14:00", returnShiftHours: 4.5,
    returnBeforeSnapshot: snapshot(3, "Bob (F35)", 3, "09:30 - 14:00"),
    returnAfterSnapshot: snapshot(2, "Alice (F35)", 3, "09:30 - 14:00"),
  }] }));
  await page.goto("/container/1/graphs/3/edit");
  const { activity } = await showScheduleActivity(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await activity.getByRole("region", { name: "Activity list" }).getByRole("button", { name: /Alice.*Bob/ }).click();
  await expect(activity.getByText("Central · F27", { exact: true })).toBeVisible();
  await expect(activity.getByText("West · F35", { exact: true })).toBeVisible();
  await expect(activity.getByRole("group", { name: "Alice", exact: true })).toContainText("Gives to Bob");
  await expect(activity.getByRole("group", { name: "Bob", exact: true })).toContainText("Gives to Alice");
  await page.screenshot({ path: testInfo.outputPath("activity-all-exchange.png") });
  await page.setViewportSize({ width: 1694, height: 864 });
  await activity.getByRole("button", { name: "View swap comparison for Alice" }).click();
  const dialog = page.getByRole("dialog", { name: "Alice to Bob" });
  const tables = dialog.getByRole("table");
  const source = dialog.getByRole("button", { name: /Source schedule.*F27/ });
  const returned = dialog.getByRole("button", { name: /Return schedule.*F35/ });
  await expect(dialog.getByText("Exchange between different schedules")).toBeVisible();
  await expect(tables).toHaveCount(2);
  await expect(tables.nth(0).getByRole("columnheader", { name: "Alice (F27)" })).toBeVisible();
  await returned.click();
  await expect(tables).toHaveCount(2);
  await expect(tables.nth(0).getByRole("columnheader", { name: "Bob (F35)" })).toBeVisible();
  await expect(tables.nth(1).getByRole("columnheader", { name: "Alice (F35)" })).toBeVisible();
  await expect(tables.getByRole("columnheader", { name: /F27/ })).toHaveCount(0);
  await expect(returned.getByText("03 Nov 2026", { exact: true })).toBeVisible();
  await expect(returned.getByText("09:30–14:00", { exact: true })).toBeVisible();
  const holiday = tables.nth(0).getByRole("rowheader", { name: /Holiday/ }).first();
  expect(await holiday.evaluate(cell => {
    const label = cell.firstElementChild!;
    return label.scrollWidth <= label.clientWidth + 1;
  })).toBe(true);
  if (captureDemoScreenshots) await dialog.screenshot({ path: testInfo.outputPath("cross-schedule-desktop.png"), scale: "css" });
  const body = dialog.getByRole("region", { name: "Swap comparison" });
  expect(await body.evaluate(element => element.scrollHeight <= element.clientHeight + 1)).toBe(true);
  await expect(tables.nth(0).getByRole("button", { name: "Bob (F35) day 3", exact: true })).toHaveText("09:30 - 14:00");
  await expect(tables.nth(1).getByRole("button", { name: "Alice (F35) day 3", exact: true })).toHaveText("09:30 - 14:00");
  const desktopShadowSpace = await body.evaluate(element => {
    const lastCard = element.firstElementChild!.lastElementChild!;
    return element.getBoundingClientRect().bottom - lastCard.getBoundingClientRect().bottom;
  });
  expect(desktopShadowSpace).toBeGreaterThanOrEqual(30);
  for (const width of [1024, 390]) {
    await page.setViewportSize({ width, height: 844 });
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    await expect(returned).toBeVisible();
    await expect(tables).toHaveCount(2);
  }
  const returnCell = tables.nth(1).getByRole("button", { name: "Alice (F35) day 3", exact: true });
  await returnCell.scrollIntoViewIfNeeded();
  await expect(returnCell).toBeInViewport({ ratio: 0.98 });
  await returnCell.click({ trial: true });
  if (!mobileWebKit) {
    await body.evaluate(element => { element.scrollTop = 0; });
    await body.hover({ position: { x: 4, y: 40 } });
    await page.mouse.wheel(0, 280);
    await expect.poll(() => body.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  }
  await body.evaluate(element => { element.scrollTop = 0; });
  await body.press("ArrowDown");
  await expect(body).toBeFocused();
  await expect.poll(() => body.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  await body.press("ArrowUp");
  await expect.poll(() => body.evaluate(element => element.scrollTop)).toBe(0);
  if (mobileWebKit) await source.press("Enter");
  else await source.click();
  await expect(tables.nth(1).getByRole("columnheader", { name: "Bob (F27)" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(activity).toBeVisible();
});

test("new graph manual columns are matrix drafts and Schedule Activity keeps offer controls", async ({ page, isMobile }) => {
  test.skip(isMobile, "Manager PC editor");
  const requests = await correctionFixture(page, "en");
  const writes: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path.includes("/graphs") && request.method() !== "GET") writes.push(path);
  });
  await page.goto("/container/1/graphs/new");
  const { activity } = await showScheduleActivity(page);
  await expect(activity.getByText("No schedule activity yet.")).toBeVisible();
  await activity.getByRole("tab", { name: /Manual shifts/ }).click();
  await expect(activity.getByRole("region", { name: "Columns" })).toHaveCount(0);
  await expect(activity.getByText("No available shifts. Enter a time range in the matrix.")).toBeVisible();
  await expect(activity.getByRole("button", { name: "Publish shift" })).toHaveCount(0);
  await activity.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Add manual column on the left" }).click();
  const column = page.getByRole("textbox", { name: "Manual column 1 header" });
  await column.locator("xpath=ancestor::th[1]").getByRole("button", { name: "Delete manual column" }).click();
  await page.getByRole("dialog", { name: "Delete manual column?" }).getByRole("button", { name: "Delete column" }).click();
  await expect(column).toHaveCount(0);
  expect(requests).toEqual([]);
  expect(writes).toEqual([]);
});

for (const language of ["en", "pl", "uk"] as const) {
  test(`compact correction history and details in ${language}`, async ({ page }, info) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await correctionFixture(page, language);
    await page.goto("/container/1/graphs/3/edit");
    const dictionary = language === "en" ? null : language === "pl" ? pl : uk;
    const label = (key: keyof typeof pl) => dictionary?.[key] ?? key;
    const expand = page.getByRole("button", { name: /^(Expand Publication|Rozwiń Publikacja|Розгорнути Публікація)$/ });
    await expect(expand).toBeVisible({ timeout: 20_000 });
    const collapse = page.getByRole("button", { name: label("Collapse sidebar"), exact: true });
    if (await collapse.isVisible()) await collapse.press("Enter");
    await expand.press("Enter");
    await page.getByRole("button", { name: label("Open details"), exact: true }).press("Enter");
    const activity = page.getByRole("dialog", { name: label("Schedule Activity") });
    await activity.getByRole("tab", { name: new RegExp(`^${label("Shift Corrections")}`) }).click();
    const list = activity.getByRole("region", { name: label("Activity list") });
    const detail = activity.getByRole("region", { name: label("Activity details") });
    await expect(list.getByRole("button")).toHaveCount(25);
    await expect(list.getByRole("button", { pressed: true })).toContainText("Oleh Protsun");
    const comment = detail.getByText(commentLabels[language].detail, { exact: true }).locator("..").locator("p");
    const decisions = [detail.getByRole("button", { name: label("Reject"), exact: true }), detail.getByRole("button", { name: label("Approve"), exact: true })];
    for (const [width, height] of [[1366, 768], [390, 844], [320, 700]]) {
      await page.setViewportSize({ width, height });
      const mobile = width < 900;
      if (mobile) await list.getByRole("button", { pressed: true }).press("Enter");
      expect(await comment.textContent()).toBe(correctionComment);
      await expect(comment.locator("strong")).toHaveCount(0);
      await expect(comment).toHaveCSS("white-space", "pre-wrap");
      expect(await comment.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
      for (const decision of decisions) {
        await expect(decision).toBeEnabled();
        expect((await decision.boundingBox())!.height).toBeGreaterThanOrEqual(42 * (mobile ? 1 : 0.6));
      }
      expect(await detail.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
      if (width !== 320) await activity.screenshot({ path: info.outputPath(`correction-${width}.png`) });
      if (mobile) await detail.getByRole("button", { name: label("Back"), exact: true }).click();
    }
    const reviewed = list.getByRole("button", { name: /Employee 2\b/ }).first();
    await reviewed.click();
    await expect(detail).toContainText("Ada Manager");
    await expect(decisions[0]).toHaveCount(0);
    await expect(decisions[1]).toHaveCount(0);
    await detail.getByRole("button", { name: label("Back"), exact: true }).click();
    await expect(reviewed).toBeFocused();
  });
}

for (const [width, language] of [[320, "en"], [375, "pl"], [390, "uk"]] as const) {
  test(`employee requests a day-off shift at ${width}px in ${language}`, async ({ page, isMobile }, info) => {
    test.setTimeout(60_000);
    await page.clock.setFixedTime(new Date("2026-08-12T10:00:00Z"));
    await page.setViewportSize({ width, height: 812 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.addInitScript(() => localStorage.setItem("gf3.auth.access-token", "day-off-fixture"));
    const requests: Record<string, unknown>[] = [];
    let submitted: unknown;
    let attempts = 0;
    await page.route("**/api/**", async route => {
      const path = new URL(route.request().url()).pathname;
      if (!path.startsWith("/api/")) return route.continue();
      let body: unknown = [];
      if (path === "/api/auth/session") body = { role: "employee", employeeId: 12, userName: "worker", displayName: "Worker" };
      else if (path === "/api/account-language") body = { language };
      else if (path === "/api/public-holiday-settings") body = { showPublicHolidays: true };
      else if (path === "/api/employee-ui-state") body = { scheduleColumnOrders: {}, readNotificationIds: [] };
      else if (path === "/api/employee-schedules" || path === "/api/employee-shift-corrections/schedules") {
        const august = {
        id: 10, containerId: 2, containerName: "Team", shopId: 4, shopName: "Central", name: "August", year: 2026, month: 8,
        publicationStatus: "public", employees: [{ id: 1, employeeId: 12, firstName: "Test", lastName: "Worker", displayOrder: 0 }],
        slots: [
          { id: 100, dayOfMonth: 12, slotNo: 1, employeeId: 12, fromTime: "08:00", toTime: "12:00", status: "ASSIGNED" },
          { id: 101, dayOfMonth: 12, slotNo: 2, employeeId: 12, fromTime: "15:00", toTime: "19:00", status: "ASSIGNED" },
        ], relatedScheduleAssignments: [{ employeeId: 12, dayOfMonth: 14, scheduleId: 11, scheduleName: "Other shop" }],
        };
        body = path === "/api/employee-schedules" ? [august] : [august, {
          ...august, id: 11, shopId: 5, shopName: "Other shop", name: "Other shop", employees: [], relatedScheduleAssignments: [],
          slots: [{ ...august.slots[0], id: 102, dayOfMonth: 14 }],
        }];
      }
      else if (path === "/api/employee-shift-corrections") {
        if (route.request().method() === "POST") {
          const request = route.request().postDataJSON();
          submitted = request;
          if (++attempts === 1 && language === "en") {
            return route.fulfill({ status: 503, json: { detail: "Could not send this test request." } });
          }
          requests.push({ ...request, id: 1, containerId: 2, employeeId: 12, year: 2026, month: 8,
            scheduleSlotId: null, originalFromTime: null, originalToTime: null, isDayOffRequest: true, status: "pending",
            comment: request.comment ?? null });
          return route.fulfill({ status: 201, json: requests[0] });
        }
        body = requests;
      }
      else if (path.includes("negotiate")) return route.fulfill({ status: 503 });
      await route.fulfill({ json: body });
    });
    await page.goto("/schedule");
    await dismissEmployeeInstallPrompt(page);
    const adjust = page.getByRole("button", { name: language === "en" ? "Request a shift correction" : language === "pl" ? "Poproś o korektę zmiany" : "Запросити коригування зміни" });
    await adjust.click();
    const dialog = page.getByRole("dialog");
    const copy = language === "pl" ? pl : language === "uk" ? uk : null;
    const next = dialog.getByRole("button", { name: copy?.Continue ?? "Continue", exact: true });
    const chooseSchedule = async () => {
      await dialog.getByRole("button", { name: /^August / }).click();
      await next.click();
    };
    await chooseSchedule();
    const dates = dialog.getByRole("radio");
    await expect(dates).toHaveCount(32);
    await expect(dialog.getByText("08:00 – 12:00", { exact: true })).toBeVisible();
    await expect(dialog.getByText("15:00 – 19:00", { exact: true })).toBeVisible();
    const selectDay = async (index: number) => {
      await dates.nth(index).scrollIntoViewIfNeeded();
      if (isMobile) await dates.nth(index).tap();
      else { await dates.nth(index).focus(); await page.keyboard.press("Enter"); }
    };
    await expect(dates.nth(14)).toBeEnabled();
    await expect(dates.nth(14)).toContainText("Other shop");
    await selectDay(14);
    await next.click();
    const crossShopInputs = dialog.locator('input[type="time"]');
    await crossShopInputs.first().fill("09:00");
    await crossShopInputs.last().fill("11:00");
    await expect(next).toBeDisabled();
    await expect(dialog.getByText(copy?.["This time overlaps another shift on the same day."] ?? "This time overlaps another shift on the same day.", { exact: true })).toBeVisible();
    await crossShopInputs.first().fill("12:00");
    await crossShopInputs.last().fill("13:00");
    await expect(next).toBeEnabled();
    await dialog.getByRole("contentinfo").getByRole("button", { name: copy?.Back ?? "Back", exact: true }).click();
    await selectDay(13);
    await expect(dates.nth(13)).toBeChecked();
    await next.click();
    const inputs = dialog.locator('input[type="time"]');
    await expect(inputs).toHaveCount(2);
    await expect(inputs.first()).toHaveValue(""); await expect(inputs.last()).toHaveValue("");
    await expect(next).toBeDisabled();
    await inputs.first().fill("08:15"); await expect(next).toBeDisabled();
    await inputs.last().fill("16:45"); await expect(next).toBeEnabled();
    await next.click();
    const comment = dialog.getByRole("textbox", { name: commentLabels[language].input });
    const draft = "  " + correctionComment + "  ";
    await comment.fill(draft);
    await expect(comment).toHaveValue(draft);
    await next.click();
    const send = dialog.getByRole("button", { name: copy?.["Send request"] ?? "Send request", exact: true });
    await expect(dialog.getByText("08:15 – 16:45", { exact: true })).toBeVisible();
    await expect(send).toBeInViewport();
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    const surface = dialog.locator('div').first();
    expect(await surface.evaluate(element => { const rect = element.getBoundingClientRect(); return element.scrollWidth <= element.clientWidth && rect.left >= 0 && rect.right <= innerWidth; })).toBe(true);
    if (captureDemoScreenshots) await dialog.screenshot({ path: info.outputPath(`day-off-${width}-${language}.png`) });
    await send.click();
    if (language === "en") {
      await expect(dialog.getByText("Could not send this test request.")).toBeVisible();
      await dialog.getByRole("button", { name: "Back", exact: true }).last().click();
      await expect(comment).toHaveValue(draft);
      await next.click();
      await send.click();
    }
    await expect(dialog.getByText(copy?.["Pending approval"] ?? "Pending approval", { exact: true })).toBeVisible();
    await dialog.getByRole("button", { name: copy?.Done ?? "Done", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(submitted).toEqual({ scheduleId: 10, dayOfMonth: 13, requestedFromTime: "08:15", requestedToTime: "16:45", comment: correctionComment });
    await adjust.click();
    await chooseSchedule();
    await expect(dates.nth(13)).toBeDisabled();
    await expect(dates.nth(13)).toContainText(copy?.["Pending approval"] ?? "Pending approval");
    await expect(next).toBeDisabled();
  });
}

test("employee correction history cards stay contained and cancel from the pending row", async ({ page, isMobile }, info) => {
  if (isMobile) await page.setViewportSize({ width: 320, height: 640 });
  await correctionFixture(page, "en");
  await page.route("**/api/auth/session", route => route.fulfill({ json: { role: "employee", employeeId: 2, displayName: "Fixture Worker" } }));
  const items = Array.from({ length: 28 }, (_, i) => ({
    id: 28 - i, scheduleId: 3, scheduleName: "North Station Schedule With A Long Localized Name",
    year: 2026, month: 11, dayOfMonth: i + 1, status: ["pending", "approved", "rejected", "cancelled"][Math.min(i, 3)],
    comment: i === 0 ? `First line\n${"LongComment".repeat(18)}` : undefined,
    reviewedByManagerName: i === 1 ? "System Manager" : undefined,
    requestType: "removeShift", originalShifts: [{ fromTime: "08:00", toTime: "12:00" }, { fromTime: "14:00", toTime: "16:00" }],
  }));
  let empty = true;
  await page.route("**/api/employee-shift-corrections/history*", route => route.fulfill({ json: { items: empty ? [] : items } }));
  await page.route("**/api/employee-shift-corrections/28/cancel", route => {
    items[0].status = "cancelled";
    return route.fulfill({ json: { ...items[0], cancelledAtUtc: "2026-12-08T12:00:00Z" } });
  });
  await page.goto("/schedule");
  await dismissEmployeeInstallPrompt(page);
  await page.getByRole("button", { name: "Request a shift correction" }).click();
  const dialog = page.getByRole("dialog", { name: "Request a shift change" });
  await dialog.getByRole("button", { name: "My requests" }).click();
  await expect(dialog.getByText("No shift correction requests.")).toBeVisible();
  await dialog.getByRole("button", { name: "Back", exact: true }).click();
  empty = false;
  await dialog.getByRole("button", { name: "My requests" }).click();
  const cards = dialog.getByRole("article");
  await expect(cards).toHaveCount(28);
  for (const [index, status] of ["Pending approval", "Approved", "Rejected", "Cancelled"].entries()) {
    await expect(cards.nth(index)).toContainText(status);
  }
  await expect(cards.first()).toContainText("08:00 – 12:00, 14:00 – 16:00");
  const pending = cards.first();
  const status = pending.getByText("Pending approval", { exact: true });
  const cancel = pending.getByRole("button", { name: "Cancel request", exact: true });
  const details = pending.locator("summary");
  await expect(cards.nth(2).locator("summary")).toHaveCount(0);
  for (const width of [320, 360, 375, 390, 414, 430, 1280]) {
    await page.setViewportSize({ width, height: 720 });
    const checkRow = () => expect.poll(async () => {
      const [badge, button] = await Promise.all([status.boundingBox(), cancel.boundingBox()]);
      return badge !== null && button !== null && badge.x + badge.width <= button.x &&
        Math.abs(badge.y + badge.height / 2 - button.y - button.height / 2) < 1;
    }).toBe(true);
    await checkRow();
    await expect(cancel.locator("svg")).toBeVisible();
    await expect(cancel.locator("span")).toHaveCSS("text-overflow", "ellipsis");
    await details.focus();
    await details.press("Enter");
    await expect(pending.getByText("Comment", { exact: true })).toBeVisible();
    await expect(pending.getByText("Reviewed by", { exact: true })).toHaveCount(0);
    expect(await cards.evaluateAll(elements => elements.every(element => element.scrollWidth <= element.clientWidth + 1))).toBe(true);
    if (width === 320 || width === 1280) await dialog.screenshot({ path: info.outputPath(`correction-history-${width}.png`), animations: "disabled" });
    await details.press("Enter");
    await expect(pending.getByText("Comment", { exact: true })).toBeHidden();
  }
  await cards.nth(1).locator("summary").click();
  await expect(cards.nth(1).getByText("System Manager")).toBeVisible();
  await expect(cards.nth(1).getByText("Comment", { exact: true })).toHaveCount(0);
  await cancel.click();
  await cards.first().getByRole("button", { name: "Confirm cancellation" }).click();
  await expect(cards.first()).toContainText("Cancelled");
  await expect(dialog.getByRole("button", { name: "Cancel request" })).toHaveCount(0);
});
