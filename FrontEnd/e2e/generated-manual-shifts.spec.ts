import { mockManagerPresence } from "./fixtures/managerPresence";
import { captureDemoScreenshots } from "./fixtures/visualEvidence";
import { expect, test, type Page } from "@playwright/test";
import { assertIsolatedBackend } from "./fixtures/isolatedBackend";
import { dismissEmployeeInstallPrompt } from "./helpers";

test.use({ actionTimeout: 10_000, launchOptions: process.platform === "win32" ? { ignoreDefaultArgs: ["--disable-accelerated-compositing"] } : {} });

async function openManualActivity(page: Page) {
  const publication = page.getByRole("button", { name: /^(Expand Publication|Rozwiń Publikacja|Розгорнути Публікація)$/ });
  const trigger = page.getByRole("button", { name: /^(Open details|Otwórz szczegóły|Відкрити подробиці)$/ });
  if (!(await trigger.isVisible())) await publication.press("Enter", { timeout: 20_000 });
  await trigger.press("Enter");
  await page.getByRole("tab", { name: /^(Manual shifts|Zmiany ręczne|Ручні зміни)/ }).click();
}

const manualColorLabels = {
  en: { settings: "Highlight colors", row: "Manual shifts", hex: "Custom HEX", input: "Accepted manual shift highlight hex color", use: "Use color", done: "Done" },
  pl: { settings: "Kolory wyróżnienia", row: "Zmiany ręczne", hex: "Własny HEX", input: "Kolor HEX wyróżnienia przyjętej ręcznej zmiany", use: "Zastosuj kolor", done: "Gotowe" },
  uk: { settings: "Кольори виділення", row: "Ручні зміни", hex: "Власний HEX", input: "HEX-колір виділення прийнятої ручної зміни", use: "Застосувати колір", done: "Готово" },
} as const;

async function openManualColor(page: Page, language: keyof typeof manualColorLabels = "en") {
  const labels = manualColorLabels[language];
  await page.getByRole("button", { name: labels.settings, exact: true }).click();
  await page.getByRole("button", { name: labels.row, exact: true }).click();
  await page.getByRole("button", { name: labels.hex, exact: true }).click();
  return labels;
}

function availableActivityRows(page: Page) {
  return page.locator('[data-activity-key^="available:"]');
}

test("real backend manual acceptance persists and refreshes both colored cells", async ({ browser }, testInfo) => {
  test.skip(!process.env.GF3_LIVE_URL, "Run through ManualShiftHighlightTests with GF3_RUN_LIVE_BROWSER=1 for an isolated authenticated SQLite backend.");
  test.setTimeout(90_000);
  const url = process.env.GF3_LIVE_URL!;
  await assertIsolatedBackend(url, process.env.GF3_LIVE_INSTANCE ?? "", process.env.GF3_LIVE_DATABASE);
  const graphId = Number(process.env.GF3_LIVE_GRAPH);
  const containerId = Number(process.env.GF3_LIVE_CONTAINER);
  const day = { chromium: 10, "webkit-laptop": 11, "webkit-iphone-x": 13, "mobile-chrome": 14 }[testInfo.project.name]!;
  const graphPath = `/api/containers/${containerId}/graphs/${graphId}`;
  const manager = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const employee = await browser.newContext({ viewport: { width: 390, height: 844 } });
  try {
    for (const [context, token] of [[manager, process.env.GF3_LIVE_MANAGER_TOKEN!], [employee, process.env.GF3_LIVE_EMPLOYEE_TOKEN!]] as const) {
      await context.addInitScript(value => {
        localStorage.setItem("gf3.auth.access-token", value);
        sessionStorage.setItem("gf3.pwa.install.dismissed", "1");
      }, token);
    }
    const managerPage = await manager.newPage();
    await managerPage.goto(`${url}/container/${containerId}/graphs/${graphId}/edit`);
    await openManualActivity(managerPage);
    await openManualColor(managerPage);
    await managerPage.getByRole("textbox", { name: "Accepted manual shift highlight hex color" }).fill("#99F6E4");
    await managerPage.getByRole("button", { name: "Use color", exact: true }).click();
    await expect(managerPage.getByRole("dialog", { name: "Choose accepted shift color" })).toHaveCount(0);
    await managerPage.getByRole("button", { name: "Done", exact: true }).click();
    await expect(managerPage.getByRole("button", { name: "Done", exact: true })).toHaveCount(0);
    const headers = managerPage.locator('table thead th');
    await expect(headers.nth(1).locator("input")).toHaveValue("Generated");
    await expect(headers.nth(1)).toHaveAttribute("draggable", "false");
    // The editor holds the edit lock; publish through the same authenticated manager session after leaving it.
    await managerPage.goto(`${url}/container/${containerId}/graphs/${graphId}`);
    const auth = { Authorization: `Bearer ${process.env.GF3_LIVE_MANAGER_TOKEN}` };
    const offered = await manager.request.post(`${url}${graphPath}/shift-swaps/manual`, { headers: auth,
      data: { manualColumnId: 7, dayOfMonth: day, fromTime: "09:00", toTime: "17:00" } });
    expect(offered.ok(), await offered.text()).toBe(true);
    const employeePage = await employee.newPage();
    await employeePage.goto(`${url}/swap`);
    await employeePage.getByRole("button", { name: "View offer details for Source" }).click();
    await employeePage.getByRole("dialog", { name: "Offer details" }).getByRole("button", { name: "Accept shift", exact: true }).click();
    await employeePage.getByRole("dialog", { name: "Accept this shift?" }).getByRole("button", { name: "Accept shift", exact: true }).click();
    await expect(employeePage.getByRole("dialog", { name: "Accept this shift?" })).toHaveCount(0);
    const cell = managerPage.getByRole("button", { name: `Generated day ${day}`, exact: true });
    await expect(cell.locator("xpath=ancestor::td")).toHaveCSS("background-color", "rgb(153, 246, 228)", { timeout: 15_000 });
    const recipient = managerPage.getByRole("button", { name: `Worker2 Test day ${day}`, exact: true });
    await expect(recipient.locator("xpath=ancestor::td")).toHaveCSS("background-color", "rgb(153, 246, 228)");
    await managerPage.reload();
    await expect(cell.locator("xpath=ancestor::td")).toHaveCSS("background-color", "rgb(153, 246, 228)");
    const detail = await manager.request.get(`${url}${graphPath}`, { headers: auth });
    const graph = await detail.json();
    const encoded = graph.note.split("[[GF3_GRAPH_META:b64:")[1].slice(0, -2);
    const meta = JSON.parse(Buffer.from(encoded, "base64url").toString("utf8"));
    expect(meta.s.find((entry: number[]) => entry[0] === -7 && entry[1] === day)[2]).toBe(-6687004);
  } finally { await manager.close(); await employee.close(); }
});

async function fixture(page: Page, language: string, availableShiftCount?: number, claimFlow = false, previewRaw?: string | Record<string, string>, workspaceMode = "pc") {
  page.on("pageerror", error => console.error(error.message));
  const employees = [1, 2].map(id => ({ id, firstName: "Worker", lastName: `Test ${id}`, hasLoginAccount: true, isOnline: false }));
  const group = { id: 1, name: "February", year: 2026, month: 2 };
  let graph = { id: 1, containerId: 1, shopId: 1, name: "Generated shifts", year: 2026, month: 2, publicationStatus: "public", allowSwap: true,
    peoplePerShift: 2, shift1Time: "08:00 - 12:00", shift2Time: "12:00 - 16:00", maxHoursPerEmpMonth: 160,
    maxConsecutiveDays: 5, maxConsecutiveFull: 3, maxFullPerMonth: 10, availabilityGroupId: 1, note: "Visible note" };
  if (availableShiftCount !== undefined) {
    const columns = Array.from({ length: Math.ceil(availableShiftCount / 28) }, (_, index) => [
      index + 1, index ? `Do obsadzenia ${index + 1}` : "Do obsadzenia",
      Object.fromEntries(Array.from({ length: Math.min(28, availableShiftCount - index * 28) }, (_, day) => [String(day + 1), "08:00 - 12:00"])),
    ]);
    graph.note = `Visible note\n\n[[GF3_GRAPH_META:${JSON.stringify({ m: columns, g: columns.map(column => column[0]) })}]]`;
  }
  if (claimFlow) graph = { ...graph, peoplePerShift: 1, shift1Time: "09:00 - 15:00", shift2Time: "15:00 - 21:00" };
  if (previewRaw) graph.note = `Visible note\n\n[[GF3_GRAPH_META:${JSON.stringify({ m: [[1, "do obstawienia", typeof previewRaw === "string" ? { "1": previewRaw } : previewRaw]], g: [1] })}]]`;
  let actor = 0;
  let versionCount = 0;
  let nextOfferId = 1;
  const claims: unknown[] = [];
  type Slot = { employeeId: number | null; dayOfMonth: number; slotNo: number; fromTime: string; toTime: string };
  const slots: Array<Slot & { id: number; scheduleId: number; status: number }> = [];
  const offers: Record<string, unknown>[] = [];
  const publications: unknown[] = [];
  const graphWrites: string[] = [];
  let manualHighlightColor = "#BAE6FD";
  const assignments = employees.map(employee => ({ id: employee.id, scheduleId: 1, employeeId: employee.id, displayOrder: employee.id - 1 }));
  await page.addInitScript(() => localStorage.setItem("gf3.auth.access-token", "fixture-token"));
  await page.route("**/api/**", async route => {
    const request = route.request(); const path = new URL(request.url()).pathname; const method = request.method();
    if (!path.startsWith("/api/")) return route.continue();
    if (path.includes("/graphs/") && !["GET", "HEAD"].includes(method)) graphWrites.push(`${method} ${path}`);
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/api/auth/session") return json(actor ? { role:"employee", employeeId:actor, userName:`employee${actor}`,displayName:`Worker ${actor}` } : { role: "manager", workspaceMode, managerId: 1, userName: "manager", displayName: "Manager", isSystemManager: true });
    if (path === "/api/account-language") return json({ language });
    if (path === "/api/containers/1/graphs/generate-preview") {
      const generated = Array.from({ length: 28 }, (_, i) => [0, 1].flatMap(shift => [1, 2].map(employeeId => ({
        id: i * 4 + shift * 2 + employeeId, scheduleId: 1, dayOfMonth: i + 1, slotNo: employeeId,
        employeeId: i === 0 && (claimFlow ? employeeId === 1 : shift === 0) ? null : employeeId, status: i === 0 && (claimFlow ? employeeId === 1 : shift === 0) ? 0 : 1,
        fromTime: claimFlow ? shift ? "15:00" : "09:00" : shift ? "12:00" : "08:00", toTime: claimFlow ? shift ? "21:00" : "15:00" : shift ? "16:00" : "12:00",
      })))).flat();
      return json({ slots: generated });
    }
    if (path === "/api/containers/1/graphs/1" && method === "PUT") { graph = { ...graph, ...request.postDataJSON() }; return route.fulfill({ status: 204 }); }
    if (path === "/api/containers/1/graphs/1/slots" && method === "POST") {
      const slot = { ...request.postDataJSON(), id: slots.length + 1, scheduleId: 1 }; slots.push(slot); return json(slot, 201);
    }
    if (path === "/api/containers/1/graphs/1/slots" && method === "PUT") {
      const groups = new Map<string, Slot[]>();
      for (const slot of request.postDataJSON().slots as Slot[]) {
        const key = `${slot.dayOfMonth}/${slot.fromTime}/${slot.toTime}`;
        groups.set(key, [...groups.get(key) ?? [], slot]);
      }
      slots.length = 0;
      for (const group of groups.values()) {
        group.sort((a, b) => a.slotNo - b.slotNo || (a.employeeId ?? Infinity) - (b.employeeId ?? Infinity));
        group.forEach((slot, index) => slots.push({
          ...slot, id: slots.length + 1, scheduleId: 1, slotNo: index + 1, status: slot.employeeId ? 1 : 0,
        }));
      }
      return route.fulfill({ status: 204 });
    }
    if (path === "/api/containers/1/graphs/1/shift-swaps/manual" && method === "POST") {
      const input = request.postDataJSON(); publications.push(input);
      const id = nextOfferId++;
      const scheduleSlotId = 1000 + id;
      slots.push({ id: scheduleSlotId, scheduleId: 1, employeeId: null, status: 0,
        dayOfMonth: input.dayOfMonth, fromTime: input.fromTime, toTime: input.toTime, slotNo: id });
      const offer = { ...input, id, scheduleId: 1, scheduleSlotId, isManagerCreated: true, status: "open",
        visibility: input.targetEmployeeId ? "private" : "public", year: 2026, month: 2 };
      offers.push(offer); return json(offer, 201);
    }
    const employeeDto = (offer: Record<string, unknown>) => {
      const partialFree = actor === 2 && offer.fromTime === "09:00" && offer.toTime === "21:00";
      const canAcceptFull = !partialFree && !(actor === 2 && offer.fromTime === "15:00");
      const canAccept = offer.status === "open" && (canAcceptFull || Boolean(offer.allowPartialAcceptance) && partialFree);
      return { scheduleSlotId: 100, scheduleName: graph.name, containerName: "Container",shopName:"Shop",fromEmployeeId:null,fromEmployeeName:"do obstawienia",manualColumnName:"do obstawienia",
        createdAtUtc:"2026-02-01T00:00:00Z", shiftHours:offer.fromTime === "09:00" && offer.toTime === "21:00" ? 12 : 6,
        currentEmployeeHoursBefore:actor===2?6:0,currentEmployeeHoursAfter:12,currentEmployeeWorkDaysBefore:1,currentEmployeeWorkDaysAfter:1,
        currentEmployeeFreeDaysBefore:27,currentEmployeeFreeDaysAfter:27,fromEmployeeHoursBefore:0,fromEmployeeHoursAfter:0,
        isCreatedByCurrentEmployee:false,isScheduleLocked:false,canCancel:false,...offer,canAccept,canAcceptFull,
        eligibleClaimWindows:canAccept ? [{fromTime:String(offer.fromTime),toTime:partialFree?"15:00":String(offer.toTime)}] : [],
        acceptanceUnavailableReason:canAccept?null:"You already work during this time." };
    };
    if (path === "/api/employee-schedules") return json([{...graph,containerName:"Container",shopName:"Shop",employees:[],slots:actor===2?[{id:90,scheduleId:1,dayOfMonth:1,slotNo:1,employeeId:2,status:"ASSIGNED",fromTime:"15:00",toTime:"21:00"}]:[]}]);
    if (path === "/api/employee-shift-swaps") return json(offers.map(employeeDto));
    if (path === "/api/employee-ui-state") return json({scheduleColumnOrders:{},readNotificationIds:[],pinnedSwapIds:[]});
    if (/^\/api\/employee-shift-swaps\/\d+\/accept$/.test(path)) {
      const input=request.postData()?request.postDataJSON():null; claims.push(input);
      const offer=offers.find(item=>item.id===Number(path.split("/").at(-2)))!;
      if (offer.fromTime==="09:00" && offer.toTime==="21:00") {
        expect(input).toEqual({fromTime:"09:00",toTime:"15:00"});
        offers.push({...offer,id:2,fromTime:"15:00",toTime:"21:00",status:"open"});
        offer.toTime="15:00";
      }
      offer.status="accepted";offer.acceptedByEmployeeId=actor;offer.acceptedByEmployeeName=`Worker ${actor}`;
      return json(employeeDto(offer));
    }
    if (path === "/api/containers/1/graphs/1/shift-swaps") return json(offers);
    if (/\/shift-swaps\/\d+\/cancel$/.test(path)) {
      const id = Number(path.split("/").at(-2));
      const index = offers.findIndex(offer => offer.id === id);
      if (index >= 0) {
        const [offer] = offers.splice(index, 1);
        const slotIndex = slots.findIndex(slot => slot.id === offer.scheduleSlotId);
        if (slotIndex >= 0) slots.splice(slotIndex, 1);
      }
      return route.fulfill({ status: 204 });
    }
    if (path === "/api/containers/1/graphs/1/versions") {
      if (method === "POST") versionCount += 1;
      return json({ currentVersionId: versionCount || null,
        versions: Array.from({ length: versionCount }, (_, index) => ({
          id: index + 1, versionNumber: index + 1, scheduleId: 1, createdAtUtc: "2026-02-01T00:00:00Z",
        })) });
    }
    if (path === "/api/containers/1/graphs/1") return json(graph);
    if (path === "/api/containers/1/graphs") return json([graph]);
    if (path === "/api/containers/1") return json({ id: 1, name: "Container" });
    if (path === "/api/employees") return json(employees);
    if (path === "/api/shops") return json([{ id: 1, name: "Shop" }]);
    if (path === "/api/availability-groups") return json([group]);
    if (path === "/api/availability-groups/1/members") return json(employees.map(employee => ({ id: employee.id, employeeId: employee.id, displayOrder: employee.id - 1 })));
    if (path === "/api/containers/1/graphs/1/employees") return json(assignments);
    if (path === "/api/containers/1/graphs/1/slots") return json(slots);
    if (path.endsWith("/shift-swaps/manual-highlight-setting")) {
      if (method === "PUT") manualHighlightColor = request.postDataJSON().highlightColor;
      return json({ highlightColor: manualHighlightColor });
    }
    if (path.endsWith("highlight-setting")) return json({ highlightColor: "#DBEAFE" });
    if (path.includes("notepad")) return json({ notes: [], state: { isExpanded: false, isPinned: false, height: 700 } });
    return json([]);
  });
  await mockManagerPresence(page, 1);
  return { publications, claims, offers, graphWrites, getNote: () => graph.note, useEmployee: (id: number) => { actor = id; } };
}

test("adjacent More previews replace each other and fit available viewport space", async ({ page }) => {
  test.setTimeout(60_000);
  const values = [
    "09:00 - 15:00, 15:00 - 21:00", "10:00 - 14:00, 16:00 - 20:00",
    "11:00 - 15:00, 17:00 - 21:00", "12:00 - 16:00, 18:00 - 22:00",
  ];
  const state = await fixture(page, "en", undefined, false, Object.fromEntries(values.map((raw, index) => [String(index + 1), raw])));
  const originalNote = state.getNote();
  await page.clock.install();
  await page.setViewportSize({ width: 1280, height: 900 });
  for (const path of ["/container/1/graphs/1", "/container/1/graphs/1/edit"]) {
    await page.goto(path);
    const buttons = page.getByRole("button", { name: "More: Shifts", exact: true });
    const popup = page.getByRole("tooltip");
    await expect(buttons).toHaveCount(4, { timeout: 20_000 });
    await buttons.first().scrollIntoViewIfNeeded();
    await page.mouse.move(0, 0);
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
    for (let index = 0; index < 3; index++) {
      const bounds = await buttons.nth(index).boundingBox();
      expect(bounds).not.toBeNull();
      await page.mouse.move(bounds!.x + bounds!.width / 2, bounds!.y + bounds!.height / 2);
      await page.clock.runFor(40);
      await expect(popup).toHaveCount(0);
    }
    await page.mouse.move(0, 0);
    await page.clock.runFor(160);
    await expect(popup).toHaveCount(0);
    await page.clock.resume();
    await buttons.nth(3).hover();
    await expect(popup).toHaveCount(1);
    await expect(popup).toHaveText("18:00 - 22:00");
    await buttons.nth(2).hover();
    await expect(popup).toHaveText("17:00 - 21:00");
    await expect(popup).toHaveCount(1);
    await expect(popup).not.toContainText("18:00 - 22:00");
    await page.mouse.move(0, 0);
    await page.keyboard.press("Escape"); await expect(popup).toHaveCount(0);
    for (const viewport of [{ width: 1280, height: 740 }, { width: 760, height: 740 }, { width: 430, height: 740 }, { width: 1280, height: 450 }]) {
      await page.setViewportSize(viewport);
      for (const index of [0, 3]) {
        const trigger = buttons.nth(index);
        await page.mouse.move(0, 0);
        await trigger.scrollIntoViewIfNeeded();
        await trigger.locator("xpath=ancestor::table/../..").evaluate(el => { el.scrollTop = 0; });
        if (viewport.height === 450) {
          await expect.poll(() => trigger.evaluate((el, first) => {
            const offset = () => {
              const r = el.getBoundingClientRect();
              return first ? r.top - 80 : r.bottom - innerHeight + 24;
            };
            const scrollParents: HTMLElement[] = [];
            let ancestor = el.closest("table")!.parentElement!.parentElement;
            while (ancestor) {
              if (/(auto|scroll)/.test(getComputedStyle(ancestor).overflowY) && ancestor.scrollHeight > ancestor.clientHeight) {
                scrollParents.push(ancestor);
              }
              ancestor = ancestor.parentElement;
            }
            window.scrollBy({ top: offset(), behavior: "instant" });
            for (const scroller of scrollParents.reverse()) scroller.scrollBy({ top: offset(), behavior: "instant" });
            const r = el.getBoundingClientRect();
            const edgeReached = first ? r.top <= 100 : r.bottom >= innerHeight - 100;
            return edgeReached && el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
          }, index === 0)).toBe(true);
          const anchor = (await trigger.boundingBox())!;
          await page.mouse.move(anchor.x + anchor.width / 2, anchor.y + anchor.height / 2);
        } else {
          await trigger.hover();
        }
        await expect(popup).toHaveCount(1);
        const geometry = await popup.evaluate((el, triggerRect) => {
          const r = el.getBoundingClientRect();
          const intersects = (other: { left: number; right: number; top: number; bottom: number }) =>
            r.left < other.right && r.right > other.left && r.top < other.bottom && r.bottom > other.top;
          const sideFits = innerWidth - triggerRect.right - 16 >= r.width || triggerRect.left - 16 >= r.width;
          return { bounded: r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight,
            coversTrigger: intersects(triggerRect), sideFits, sideSeparated: r.left >= triggerRect.right || r.right <= triggerRect.left,
            coversNeighbor: sideFits && Array.from(document.querySelectorAll('button[aria-label="More: Shifts"]')).some(button => intersects(button.getBoundingClientRect())) };
        }, await trigger.evaluate(el => {
          const r = el.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
        }));
        if (viewport.height === 450) {
          const anchor = await trigger.boundingBox();
          expect(anchor).not.toBeNull();
          if (index === 0) expect(anchor!.y).toBeLessThanOrEqual(100);
          else expect(anchor!.y + anchor!.height).toBeGreaterThanOrEqual(viewport.height - 100);
        }
        expect(geometry.bounded).toBe(true);
        expect(geometry.coversTrigger).toBe(false);
        if (geometry.sideFits) expect(geometry.sideSeparated).toBe(true);
        expect(geometry.coversNeighbor).toBe(false);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        await page.keyboard.press("Escape"); await expect(popup).toHaveCount(0);
      }
    }
    await page.setViewportSize({ width: 1280, height: 900 });
  }
  expect(state.graphWrites).toEqual([]); expect(state.publications).toEqual([]); expect(state.claims).toEqual([]);
  expect(state.getNote()).toBe(originalNote);
});

test("compact manual demand survives editor, profile and employee phone", async ({ page }, testInfo) => {
  test.setTimeout(60_000);
  const raw = "09:00 - 15:00, 15:00 - 21:00, 09:00 - 15:00";
  const state = await fixture(page, "en", undefined, false, raw);
  const originalNote = state.getNote();
  await page.setViewportSize({ width: 1280, height: 900 });
  for (const path of ["/container/1/graphs/1/edit", "/container/1/graphs/1"]) {
    await page.goto(path);
    const more = page.getByRole("button", { name: "More: Shifts", exact: true });
    await expect(more).toHaveCount(1, { timeout: 20_000 });
    await expect(more).toHaveCSS("color", "rgb(37, 99, 235)");
    const cell = more.locator("xpath=ancestor::td");
    await expect(cell).toHaveText("09:00 - 15:00, More");
    // The table may distribute spare space; verify the automatic content width before stretching.
    expect(await page.locator("col").nth(1).evaluate(el => Number((el as HTMLElement).style.getPropertyValue("--matrix-column-width").match(/\d+/)?.[0]))).toBeLessThan(300);
    await more.hover();
    const popup = page.getByRole("tooltip");
    await expect(popup).toBeVisible();
    await expect(popup.locator(":scope > div")).toHaveText(["09:00 - 15:00", "15:00 - 21:00"]);
    await popup.hover(); await expect(popup).toBeVisible();
    await page.keyboard.press("Escape"); await expect(popup).toHaveCount(0);
  }
  state.useEmployee(2);
  await page.goto("/schedule");
  await dismissEmployeeInstallPrompt(page);
  for (const width of [320, 375, 390]) {
    await page.setViewportSize({ width, height: 740 });
    const more = page.getByRole("button", { name: "More: Shifts", exact: true });
    await more.scrollIntoViewIfNeeded();
    if (testInfo.project.use.hasTouch) await more.tap(); else await more.click();
    const popup = page.getByRole("tooltip");
    await expect(popup).toBeVisible();
    await expect(popup.locator(":scope > div")).toHaveText(["09:00 - 15:00", "15:00 - 21:00"]);
    expect(await popup.evaluate(el => {
      const r = el.getBoundingClientRect();
      return el.parentElement === document.body && r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight && el.scrollWidth <= el.clientWidth;
    })).toBe(true);
    expect(await more.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    if (captureDemoScreenshots) await page.screenshot({ path: testInfo.outputPath(`manual-preview-${width}.png`) });
    const scroll = more.locator("xpath=ancestor::table/..");
    await scroll.evaluate(el => { el.scrollLeft = 0; el.dispatchEvent(new Event("scroll")); });
    await expect(popup).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  expect(state.publications).toEqual([]); expect(state.claims).toEqual([]);
  expect(state.getNote()).toBe(originalNote);
});

test("manager phone keeps compact More visible under automatic width cap", async ({ page }, testInfo) => {
  const state = await fixture(page, "en", undefined, false, Array(30).fill("09:00 - 15:00").join(", "), "phone");
  const originalNote = state.getNote();
  await page.goto("/container/1/graphs/1");
  for (const width of [320, 375, 390, 430]) {
    await page.setViewportSize({ width, height: 740 });
    const more = page.getByRole("button", { name: "More: Shifts", exact: true });
    const openPreview = () => testInfo.project.use.hasTouch ? more.tap() : more.click();
    await expect(more).toBeVisible({ timeout: 20_000 });
    await more.scrollIntoViewIfNeeded();
    await expect(more).toBeVisible();
    expect(await more.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await openPreview();
    const popup = page.getByRole("tooltip");
    await expect(popup).toBeVisible();
    await expect(popup.locator(":scope > div")).toHaveCount(29);
    expect(await popup.evaluate(el => {
      const r = el.getBoundingClientRect();
      return el.scrollHeight > el.clientHeight && r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight && r.height <= 320;
    })).toBe(true);
    await popup.evaluate(el => { el.scrollTop = 200; });
    await expect(popup).toBeVisible();
    await page.keyboard.press("Escape"); await expect(popup).toHaveCount(0);
    await openPreview(); await expect(popup).toBeVisible();
    await page.locator("body").dispatchEvent("pointerdown"); await expect(popup).toHaveCount(0);
    await openPreview(); await expect(popup).toBeVisible();
    await more.locator("xpath=ancestor::table/..").evaluate(el => el.dispatchEvent(new Event("scroll")));
    await expect(popup).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  expect(state.graphWrites).toEqual([]); expect(state.publications).toEqual([]); expect(state.claims).toEqual([]);
  expect(state.getNote()).toBe(originalNote);
});

test("manual color retains confirmed value when the server rejects saving", async ({ page }) => {
  await fixture(page, "en", 0);
  await page.route("**/shift-swaps/manual-highlight-setting", route => route.request().method() === "PUT"
    ? route.fulfill({ status: 409, contentType: "application/problem+json", body: JSON.stringify({ title: "Color conflict", detail: "Color conflict" }) })
    : route.fallback());
  await page.goto("/container/1/graphs/1/edit");
  await openManualActivity(page);
  await openManualColor(page);
  await page.getByRole("textbox", { name: "Accepted manual shift highlight hex color" }).fill("#AABBCC");
  await page.getByRole("button", { name: "Use color", exact: true }).click();
  await page.getByRole("button", { name: "Done", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Schedule Activity" }).getByText("Color conflict", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Custom HEX", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Accepted manual shift highlight hex color" })).toHaveValue("#AABBCC");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await openManualColor(page);
  await expect(page.getByRole("textbox", { name: "Accepted manual shift highlight hex color" })).toHaveValue("#BAE6FD");
});

for (const count of [0, 1, 5, 30, 62]) {
  test(`manual shifts bounded list with ${count} shifts`, async ({ page, browserName }, testInfo) => {
    test.setTimeout(60_000);
    await fixture(page, "en", count);
    await page.goto("/container/1/graphs/1/edit");
    const expand = page.getByRole("button", { name: "Expand Publication", exact: true });
    await expect(expand).toBeVisible({ timeout: 20_000 });
    const labels = await page.locator('button[aria-label^="Expand "]').evaluateAll(buttons => buttons.map(button => button.getAttribute("aria-label")));
    expect(labels.filter(label => label !== "Expand header")).toEqual(["Expand Schedule Details", "Expand Employees", "Expand Publication", "Expand Bind Information"]);
    await expect(page.locator("#graph-note")).toHaveCount(0);
    await openManualActivity(page);
    const card = page.getByRole("dialog", { name: "Schedule Activity" });
    const list = card.getByRole("region", { name: "Activity list" });
    const rows = availableActivityRows(page);
    await expect(card.getByRole("button", { name: /Show all|Show less|Load more/ })).toHaveCount(0);
    if (!count) {
      await expect(rows).toHaveCount(0);
      await expect(card.getByRole("button", { name: "Publish shift", exact: true })).toHaveCount(0);
      return;
    }
    await expect(rows).toHaveCount(count);
    for (const width of [1280, 375, 320]) {
      await page.setViewportSize({ width, height: 740 });
      const metrics = await list.evaluate(element => ({ height: element.clientHeight, content: element.scrollHeight, overflow: getComputedStyle(element).overflowY }));
      expect(metrics.height).toBeLessThan(740);
      expect(metrics.overflow).toBe("auto");
      if (count >= 30) {
        expect(metrics.content).toBeGreaterThan(metrics.height);
        await list.scrollIntoViewIfNeeded();
        if (browserName === "webkit" && testInfo.project.use.isMobile) {
          await list.evaluate(element => element.scrollBy({ top: 650 }));
        } else {
          await list.hover();
          await page.mouse.wheel(0, 650);
        }
        await expect.poll(() => list.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
      }
      const last = rows.last();
      await last.scrollIntoViewIfNeeded();
      if (testInfo.project.use.hasTouch) await last.tap();
      else await last.click();
      await expect(last).toHaveAttribute("aria-pressed", "true");
      expect(await card.evaluate(element => element.scrollWidth > element.clientWidth + 1)).toBe(false);
      if (captureDemoScreenshots && count === 62 && width === 375) await card.screenshot({ path: testInfo.outputPath("scrollable-manual-shifts-375.png") });
      if (width < 900) await card.getByRole("button", { name: "Back", exact: true }).click();
      await list.evaluate(element => { element.scrollTop = 0; });
      await expect(last).toHaveAttribute("aria-pressed", "true");
    }
  });
}

for (const language of ["en", "pl", "uk"]) {
  test(`generated shifts responsive flow ${language}`, async ({ page }, testInfo) => {
    test.setTimeout(language === "en" ? 150_000 : 90_000);
    await page.emulateMedia({ reducedMotion: "reduce" });
    const fixtureState = await fixture(page, language);
    await page.goto("/container/1/graphs/1/edit");
    // The fixture serves this language through the same account-language API the app uses.
    const dialogLabels = { en: "Schedule Activity", pl: "Aktywność grafiku", uk: "Активність розкладу" };
    const backLabels = { en: "Back", pl: "Wstecz", uk: "Назад" };
    const generateLabels = { en: "Generate", pl: "Generuj", uk: "Згенерувати" };
    const generate = page.getByRole("button", { name: generateLabels[language as keyof typeof generateLabels], exact: true });
    const expandDetails = page.getByRole("button", { name: /Expand Schedule Details|Rozwiń Szczegóły grafiku|Розгорнути Дані графіка/, exact: true });
    await expect(expandDetails).toBeVisible({ timeout: 20_000 });
    await expandDetails.focus();
    await page.keyboard.press("Enter");
    await expect(generate).toBeVisible(); await generate.click();
    await expect(page.getByRole("columnheader", { name: "do obstawienia", exact: true })).toBeVisible();
    const card = page.getByRole("dialog", { name: dialogLabels[language as keyof typeof dialogLabels], exact: true });
    await openManualActivity(page);
    const colorLabels = await openManualColor(page, language as keyof typeof manualColorLabels);
    await page.getByRole("textbox", { name: colorLabels.input }).fill("#99F6E4");
    await page.getByRole("button", { name: colorLabels.use, exact: true }).click();
    await card.getByRole("button", { name: colorLabels.done, exact: true }).click();
    await expect(card.getByRole("button", { name: colorLabels.done, exact: true })).toHaveCount(0);
    await openManualColor(page, language as keyof typeof manualColorLabels);
    await expect(page.getByRole("textbox", { name: colorLabels.input })).toHaveValue("#99F6E4");
    await page.keyboard.press("Escape");
    await page.keyboard.press("Escape");
    const rows = availableActivityRows(page);
    await expect(rows).toHaveCount(2);
    for (const width of [1280, 375, 390, 430, 320]) {
      await page.setViewportSize({ width, height: 900 });
      const row = rows.nth(1);
      await row.scrollIntoViewIfNeeded();
      if (testInfo.project.use.hasTouch) await row.tap();
      else await row.click();
      await expect(row).toHaveAttribute("aria-pressed", "true");
      const overflow = await card.evaluate(element => element.scrollWidth - element.clientWidth);
      expect(overflow, `card overflow at ${width}`).toBeLessThanOrEqual(1);
      if (width <= 480) {
        const overflowingTabs = await card.getByRole("tab").evaluateAll(tabs => tabs
          .filter(tab => tab.scrollWidth > tab.clientWidth + 1)
          .map(tab => tab.getAttribute("aria-label")));
        expect(overflowingTabs, `tab labels or count pills overflow at ${width}`).toEqual([]);
      }
      if (captureDemoScreenshots && (width === 375 || width === 1280)) await card.screenshot({ path: testInfo.outputPath(`manual-shifts-${width}.png`) });
      if (width < 900) await card.getByRole("button", { name: backLabels[language as keyof typeof backLabels], exact: true }).click();
    }
    await rows.nth(0).press("Space");
    await expect(rows.nth(0)).toHaveAttribute("aria-pressed", "true");
    expect(fixtureState.publications).toEqual([]);
    if (language === "en") {
      await page.setViewportSize({ width: 1280, height: 900 });
      await card.getByRole("button", { name: "Publish shift", exact: true }).click();
      await expect(rows).toHaveCount(1);
      await card.getByRole("button", { name: "Specific employee", exact: true }).click();
      const employeePicker = card.getByRole("button", { name: "employee list", exact: true });
      await employeePicker.click();
      const employees = page.getByRole("listbox", { name: "employee list", exact: true });
      const recipient = employees.getByRole("option", { name: "Worker Test 2", exact: true });
      if (testInfo.project.use.hasTouch) await recipient.tap();
      else await recipient.click();
      await expect(employeePicker).toContainText("Worker Test 2");
      await card.getByRole("button", { name: "Publish shift", exact: true }).click();
      await expect(rows).toHaveCount(0);
      await expect(card.getByRole("button", { name: /Offered \(2\)/ })).toHaveAttribute("aria-expanded", "true");
      const activity = page.getByRole("dialog", { name: "Schedule Activity" });
      await expect(activity.locator('[data-activity-key^="publish:"]')).toHaveCount(2);
      expect(fixtureState.publications).toEqual([]);
      await page.getByRole("dialog", { name: "Schedule Activity" }).getByRole("button", { name: "Close", exact: true }).click();
      await openManualActivity(page);
      await expect(card.getByRole("button", { name: /Offered \(2\)/ })).toBeVisible();
      await page.getByRole("dialog", { name: "Schedule Activity" }).getByRole("button", { name: "Close", exact: true }).click();
      await page.getByRole("button", { name: "Save", exact: true }).first().click();
      await page.getByRole("dialog", { name: "Save schedule", exact: true }).getByRole("button", { name: "Save", exact: true }).click();
      await expect.poll(() => fixtureState.publications.length).toBe(2);
      expect(fixtureState.publications).toEqual([
        { manualColumnId: 1, dayOfMonth: 1, fromTime: "08:00", toTime: "12:00", targetEmployeeId: null, allowPartialAcceptance: false },
        { manualColumnId: 1, dayOfMonth: 1, fromTime: "08:00", toTime: "12:00", targetEmployeeId: 2, allowPartialAcceptance: false },
      ]);
      await expect(page).toHaveURL(/\/container\/1\/graphs\/1$/, { timeout: 20_000 });
      await page.goto("/container/1/graphs/1/edit");
      await expect(page.getByRole("textbox", { name: "Manual column 1 header" })).toHaveValue("do obstawienia", { timeout: 20_000 });
      await openManualActivity(page);
      await expect(rows).toHaveCount(0);
      await card.locator('[data-activity-key^="offer:"]').first().click();
      await card.getByRole("button", { name: "Cancel shift on 01 Feb", exact: true }).first().click();
      await expect(rows).toHaveCount(1);
    }
  });
}

for (const flexible of [true, false]) {
  test(`manager combined offer and occupied recipient ${flexible ? "partial and final claim" : "strict overlap"}`, async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const employeeViewport = page.viewportSize();
    await page.setViewportSize({ width: 1280, height: 900 });
    const state = await fixture(page, "en", undefined, true);
    await page.goto("/container/1/graphs/1/edit");
    await page.getByRole("button", { name: "Expand Schedule Details", exact: true }).focus({ timeout: 20_000 });
    await page.keyboard.press("Enter");
    await page.getByRole("button", {name:"Generate",exact:true}).click();
    await expect(page.getByRole("columnheader", { name: "do obstawienia", exact: true })).toBeVisible();
    await openManualActivity(page);
    const card = page.getByRole("dialog", { name: "Schedule Activity" });
    await availableActivityRows(page).filter({ hasText: "09:00 – 21:00" }).click();
    if(flexible) await card.getByRole("button",{name:"Allow custom time",exact:true}).click();
    await card.getByRole("button",{name:"Publish shift",exact:true}).click();
    await page.getByRole("dialog", { name: "Schedule Activity" }).getByRole("button", { name: "Close", exact: true }).click();
    await page.getByRole("button",{name:"Save",exact:true}).first().click();
    await page.getByRole("dialog",{name:"Save schedule",exact:true}).getByRole("button",{name:"Save",exact:true}).click();
    await expect.poll(()=>state.publications.length).toBe(1);
    expect(state.publications[0]).toEqual({manualColumnId:1,dayOfMonth:1,fromTime:"09:00",toTime:"21:00",targetEmployeeId:null,allowPartialAcceptance:flexible});
    await expect(page).toHaveURL(/\/container\/1\/graphs\/1$/, { timeout: 20_000 });
    if (employeeViewport) await page.setViewportSize(employeeViewport);
    state.useEmployee(2); await page.goto("/swap"); await dismissEmployeeInstallPrompt(page);
    await page.getByRole("button",{name:"View offer details for Generated shifts"}).click();
    const details=page.getByRole("dialog",{name:"Offer details"});
    if (!flexible) {
      await expect(details.getByText("You already work during this time.", { exact: true })).toBeVisible();
      await expect(details.getByRole("button", { name: "Accept shift", exact: true, includeHidden: true })).toHaveCount(0);
      await expect(page.getByRole("dialog", { name: "Accept this shift?" })).toHaveCount(0);
      expect(state.claims).toEqual([]);
      return;
    }
    await expect(details).toContainText("you can claim 09:00–15:00");
    if (captureDemoScreenshots) await details.screenshot({ path: testInfo.outputPath("claim-period.png") });
    await expect(details.getByRole("button",{name:"Full shift",exact:true})).toHaveCount(0);
    await details.getByRole("button",{name:"Accept shift",exact:true}).click();
    const confirm=page.getByRole("dialog",{name:"Accept this shift?"});await expect(confirm).toContainText("09:00–15:00 (6h)");
    await confirm.getByRole("button",{name:"Accept shift",exact:true}).click();
    await expect(confirm).toHaveCount(0);await expect.poll(()=>state.claims.length).toBe(1);
    await expect(page.getByRole("button",{name:"View offer details for Generated shifts"})).toHaveCount(1);
    state.useEmployee(3);await page.goto("/swap"); await dismissEmployeeInstallPrompt(page);
    await page.getByRole("button",{name:"View offer details for Generated shifts"}).click();
    const receivedShift = details.getByRole("region", { name: "Shift you receive", exact: true });
    await expect(receivedShift.getByText("15:00 – 21:00", { exact: true })).toBeVisible();
    await details.getByRole("button",{name:"Accept shift",exact:true}).click();
    await confirm.getByRole("button",{name:"Accept shift",exact:true}).click();
    await expect.poll(()=>state.claims.length).toBe(2);expect(state.offers.every(offer=>offer.status==="accepted")).toBe(true);
  });
}
