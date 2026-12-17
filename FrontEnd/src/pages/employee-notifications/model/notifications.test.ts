import { beforeEach as beforeEnglishTest } from "vitest";
import { setLanguage as setTestLanguage } from "@shared/i18n";
import { describe, expect, it } from "vitest";
import contract from "./notificationContract.fixture.json";
import type { ShiftSwap } from "@entities/shift-swaps";
import type { EmployeeSchedule } from "@entities/employee-schedule";
import type { EmployeeAvailabilityGroup } from "@entities/employee-availability";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import { getEmployeeAvailabilityNotificationId, getEmployeeOpenShiftNotificationId, getEmployeeScheduleNotificationId, getEmployeeSwapAcceptedNotificationId, getEmployeeSwapNotificationId } from "@shared/lib/employeeNotificationReadState";
import {
  buildEmployeeNotificationItems,
  employeeNotificationRetentionMs,
  formatEmployeeNotificationExpiry,
  getUnreadEmployeeNotificationTargets,
  isEmployeeNotificationRead,
  isOpenShiftPostedNotification,
  type EmployeeRealtimeNotificationLike,
} from "./notifications";

beforeEnglishTest(() => setTestLanguage("en"));

it("retains a single owner overdue item after cancellation and keeps its read ID, deadline and deep link", () => {
  const occurrence = "2026-05-10T10:00:00.000Z";
  const swap = createSwap({
    id: 21, isManagerCreated: false, isCreatedByCurrentEmployee: true, visibility: "public",
    overdueNotifiedAtUtc: occurrence, autoCancelAtUtc: "2026-05-17T10:00:00.000Z",
  });
  setTestLanguage("pl");
  const items = buildEmployeeNotificationItems([], [
    swap, { ...swap, id: 22, isCreatedByCurrentEmployee: false }, { ...swap, id: 23, isManagerCreated: true },
    { ...swap, id: 24, visibility: "private" },
  ], [], [], TEST_NOW_MS).filter(item => item.id.startsWith("swap-overdue:"));
  expect(items).toHaveLength(1);
  expect(items[0]).toMatchObject({
    id: "swap-overdue:21", readIds: ["swap-overdue:21"], actionPath: "/swap?swapId=21",
    occurredAtUtc: occurrence, tone: "swap", title: "Twoja oferta jest po terminie",
    body: "Twoja oferta z dnia 10.05.2026 jest po terminie. Zostanie automatycznie anulowana 17.05.2026, 12:00. Możesz anulować ją wcześniej samodzielnie.",
  });
  const targets = getUnreadEmployeeNotificationTargets([], [swap], [], [], new Set(), TEST_NOW_MS);
  expect(targets).toMatchObject({ alerts: true, swap: true });
  const cancelled = { ...swap, status: "cancelled" as const };
  expect(buildEmployeeNotificationItems([], [cancelled], [], [], TEST_NOW_MS)[0]).toMatchObject({
    id: items[0].id, body: expect.stringContaining("historii wymian"),
  });
  expect(isEmployeeNotificationRead(items[0], new Set([items[0].id]))).toBe(true);
  expect(buildEmployeeNotificationItems([], [cancelled], [], [], Date.parse(occurrence) + employeeNotificationRetentionMs)).toEqual([]);
});

const TEST_NOW_MS = Date.parse("2026-05-10T12:00:00.000Z");

function createSwap(overrides: Partial<ShiftSwap> = {}): ShiftSwap {
  return {
    id: 1,
    scheduleId: 10,
    scheduleSlotId: 100,
    scheduleName: "Morning schedule",
    containerName: "Main container",
    shopName: "Central shop",
    year: 2026,
    month: 5,
    dayOfMonth: 10,
    fromTime: "09:00",
    toTime: "14:00",
    fromEmployeeId: null,
    fromEmployeeName: "Manual column",
    targetEmployeeId: null,
    targetEmployeeName: null,
    acceptedByEmployeeId: null,
    acceptedByEmployeeName: null,
    visibility: "public",
    status: "open",
    createdAtUtc: "2026-05-10T09:00:00.000Z",
    acceptedAtUtc: null,
    shiftHours: 5,
    currentEmployeeHoursBefore: 0,
    currentEmployeeHoursAfter: 5,
    currentEmployeeWorkDaysBefore: 0,
    currentEmployeeWorkDaysAfter: 1,
    currentEmployeeFreeDaysBefore: 31,
    currentEmployeeFreeDaysAfter: 30,
    fromEmployeeHoursBefore: 0,
    fromEmployeeHoursAfter: 0,
    isManagerCreated: true,
    manualColumnId: 55,
    manualColumnName: "Open shift",
    isCreatedByCurrentEmployee: false,
    isScheduleLocked: false,
    canAccept: true,
    canCancel: false,
    ...overrides,
  };
}

function createNotification(overrides: Partial<EmployeeRealtimeNotificationLike> = {}): EmployeeRealtimeNotificationLike {
  return {
    id: "open-shift:1",
    kind: "shiftSwap",
    reason: "manager-manual-shift-offer-created",
    occurredAtUtc: "2026-05-10T10:00:00.000Z",
    scheduleId: 10,
    graphId: 10,
    shiftSwapId: 1,
    ...overrides,
  };
}

it("derives one persistent sender-only rejection and removes the incoming notification", () => {
  const occurrence = "2026-05-10T10:00:00.000Z";
  const open = createSwap({ visibility: "private", isManagerCreated: false, targetEmployeeName: "Anna Nowak", status: "open" });
  const incoming = createNotification({ id: "swap-public:1", reason: "employee-swap-created" });
  expect(buildEmployeeNotificationItems([incoming], [open], [], [], TEST_NOW_MS).map(item => item.id)).toEqual(["swap-public:1"]);
  expect(buildEmployeeNotificationItems([incoming], [], [], [], TEST_NOW_MS)).toEqual([]);
  const rejected = { ...open, status: "rejected" as const, rejectedAtUtc: occurrence, isCreatedByCurrentEmployee: true };
  const items = buildEmployeeNotificationItems([], [rejected, rejected, { ...rejected, id: 2, isCreatedByCurrentEmployee: false }], [], [], TEST_NOW_MS);
  expect(items).toHaveLength(1);
  expect(items[0]).toMatchObject({
    id: "swap-rejected:1", title: "Offer rejected", body: "Your private swap offer was rejected by Anna Nowak.",
    meta: expect.stringMatching(/Morning schedule.*09:00–14:00.*Central shop/),
    occurredAtUtc: occurrence, actionPath: "/swap?swapId=1", actionLabel: "View swap offer",
  });
  expect(isEmployeeNotificationRead(items[0], new Set(["swap-rejected:1"]))).toBe(true);
  expect(buildEmployeeNotificationItems([], [rejected], [], [], Date.parse(occurrence) + employeeNotificationRetentionMs)).toEqual([]);
});

describe("availability deadline reminders", () => {
  const end = Date.parse("2026-10-25T10:00:00Z");
  const hour = 3_600_000;
  const before = (hours: number) => new Date(end - hours * hour).toISOString();
  const group: EmployeeAvailabilityGroup = {
    id: 8, name: "Central", year: 2026, month: 11,
    visibleFromUtc: before(240), visibleToUtc: before(0),
    notificationId: "availability-public:8:old", notificationOccurredAtUtc: before(240),
    canSubmit: true, isEditLocked: false, slots: [],
    reminders: ([24, 6, 1] as const).map((hours, index) => ({
      notificationId: "availability-reminder:8:" + hours,
      hours, occurredAtUtc: before(hours), expiresAtUtc: before([6, 1, 0][index]),
    })),
  };
  const at = (hours: number, entry = group) =>
    buildEmployeeNotificationItems([], [], [], [entry], end - hours * hour);

  it("uses the API windows even after the publication expires and never replays older stages", () => {
    expect(at(24.1)).toEqual([]);
    for (const [hours, stage] of [[24, 24], [6.01, 24], [6, 6], [1.01, 6], [1, 1], [0.01, 1]]) {
      const id = "availability-reminder:8:" + stage;
      const result = at(hours);
      expect(result).toHaveLength(1);
      expect(result[0]).toMatchObject({
        id, readIds: [id], tone: "availability", actionPath: "/availability",
        title: "Availability reminder · " + stage + "h", occurredAtUtc: before(stage),
        body: "„Central” · November 2026 · until 25.10 11:00",
      });
      expect(isEmployeeNotificationRead(result[0], new Set(["availability-public:8:old"]))).toBe(false);
      expect(isEmployeeNotificationRead(result[0], new Set([id]))).toBe(true);
    }
    const [stage] = at(6);
    expect(formatEmployeeNotificationExpiry(stage.occurredAtUtc, end - 6 * hour, stage.expiresAtUtc))
      .toBe("This notification will be deleted in 5h.");
    expect(at(0)).toEqual([]);
    expect(at(-1)).toEqual([]);
  });

  it("removes a submitted or automatic form and treats the next stage as separately unread", () => {
    expect(at(6, { ...group, employeeLastModifiedAtUtc: before(9) })).toEqual([]);
    expect(at(6, { ...group, isAutomatic: true })).toEqual([]);
    expect(at(6, { ...group, reminders: undefined })).toEqual([]);
    const read = new Set([at(24)[0].id]);
    expect(getUnreadEmployeeNotificationTargets([], [], [], [group], read, end - 23 * hour))
      .toMatchObject({ alerts: false, availability: false });
    expect(getUnreadEmployeeNotificationTargets([], [], [], [group], read, end - 6 * hour))
      .toMatchObject({ alerts: true, availability: true });
  });
});

describe("employee notification model", () => {
  it("uses publication identity and real eligibility time, retains closed forms, and preserves legacy reads", () => {
    const group: EmployeeAvailabilityGroup = { id: 31, name: "My name", year: 2026, month: 11,
      visibleFromUtc: "2026-10-19T09:00:00+00:00", visibleToUtc: "2026-10-19T12:00:05+00:00",
      publishedAtUtc: contract.nowUtc, notificationOccurredAtUtc: contract.nowUtc, canSubmit: false, isEditLocked: false, slots: [] };
    const now = Date.parse(contract.nowUtc) + 30_000;
    const item = buildEmployeeNotificationItems([], [], [], [group], now)[0];
    expect(item.id).toBe("availability-public:31:published:" + contract.nowUtc);
    expect(item.occurredAtUtc).toBe(contract.nowUtc);
    expect(item.title).toBe("Availability closed");
    expect(item.body).toBe("„My name” · November 2026");
    expect(item.body).toContain("My name");
    expect(item.actionPath).toBe("/availability");
    expect(isEmployeeNotificationRead(item, new Set([item.id]))).toBe(true);
    expect(buildEmployeeNotificationItems([], [], [], [group], Date.parse(contract.nowUtc) + employeeNotificationRetentionMs)).toEqual([]);
    expect(buildEmployeeNotificationItems([], [], [], [{ ...group, visibleFromUtc: "2026-10-20T09:00:00+00:00" }], now)).toEqual([]);
    const legacy = buildEmployeeNotificationItems([], [], [], [{ ...group, publishedAtUtc: null, notificationOccurredAtUtc: null }], now)[0];
    expect(legacy.id).toBe("availability-public:31:2026-10-19T09:00:00+00:00");
    expect(isEmployeeNotificationRead(legacy, new Set([legacy.id]))).toBe(true);
    const edited = buildEmployeeNotificationItems([], [], [], [{ ...group, publishedAtUtc: null,
      notificationId: legacy.id, visibleFromUtc: "2026-10-19T10:00:00+00:00" }], now)[0];
    expect(edited.id).toBe(legacy.id);
  });

  it("applies the shared cap with deterministic ordinal identity ordering on tied event times", () => {
    const items = buildEmployeeNotificationItems([], Array.from({ length: 85 }, (_, index) =>
      createSwap({ id: index + 1, createdAtUtc: contract.nowUtc })), [], [], Date.parse(contract.nowUtc));
    expect(items).toHaveLength(contract.limit);
    expect(items.map(x => x.id)).toEqual(Array.from({ length: 85 }, (_, index) => `open-shift:${index + 1}`).sort().slice(0, contract.limit));
  });

  it("preserves canonical System.Text.Json timestamps and all backend push IDs byte for byte", () => {
    expect([
      getEmployeeAvailabilityNotificationId(1, "2026-10-19T11:58:00+00:00", contract.nowUtc), getEmployeeOpenShiftNotificationId(2),
      getEmployeeScheduleNotificationId(1, "2026-10-19T11:00:00+00:00"), getEmployeeSwapAcceptedNotificationId(3), getEmployeeSwapNotificationId(1),
    ]).toEqual(contract.ids);
    expect(employeeNotificationRetentionMs).toBe(contract.retentionDays * 86_400_000);
  });

  it("uses canonical deep links for open, manual and accepted own swaps", () => {
    const items = buildEmployeeNotificationItems([], [
      createSwap({ id: 1 }), createSwap({ id: 2, isManagerCreated: false, manualColumnId: null }),
      createSwap({ id: 3, status: "accepted", isCreatedByCurrentEmployee: true, acceptedAtUtc: "2026-05-10T10:00:00+00:00" }),
    ], [], [], TEST_NOW_MS);
    expect(items.map(item => [item.id, item.actionPath]).sort()).toEqual([
      ["open-shift:1", "/swap?swapId=1"], ["swap-accepted:3", "/swap?swapId=3"], ["swap-public:2", "/swap?swapId=2"],
    ]);
  });

  it("keeps only manager-created open shifts and ignores schedule-change noise", () => {
    const items = buildEmployeeNotificationItems(
      [
        createNotification(),
        createNotification({
          id: "schedule:10",
          kind: "schedule",
          reason: "manager-schedule-updated",
          shiftSwapId: null,
        }),
      ],
      [
        createSwap(),
        createSwap({ id: 2, status: "accepted", createdAtUtc: "2026-05-10T11:00:00.000Z" }),
        createSwap({ id: 3, isManagerCreated: false, isCreatedByCurrentEmployee: true, createdAtUtc: "2026-05-10T12:00:00.000Z" }),
      ],
      [],
      [],
      TEST_NOW_MS,
    );

    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      id: "open-shift:1",
      title: "Open shift",
      actionPath: "/swap?swapId=1",
    });
    expect(items[0]?.body).toContain("Morning schedule");
  });

  it("deduplicates live and snapshot notifications and sorts newest first", () => {
    const items = buildEmployeeNotificationItems(
      [
        createNotification({
          id: "open-shift:2",
          shiftSwapId: 2,
          scheduleId: 11,
          occurredAtUtc: "2026-05-10T12:00:00.000Z",
        }),
        createNotification({
          id: "open-shift:1",
          shiftSwapId: 1,
          occurredAtUtc: "2026-05-10T10:00:00.000Z",
        }),
      ],
      [
        createSwap({ id: 1, createdAtUtc: "2026-05-10T09:00:00.000Z" }),
        createSwap({ id: 2, scheduleId: 11, createdAtUtc: "2026-05-10T12:00:00.000Z" }),
      ],
      [],
      [],
      TEST_NOW_MS,
    );

    expect(items.map(item => item.id)).toEqual(["open-shift:2", "open-shift:1"]);
  });

  it("falls back to current open shift when realtime event has no shift id", () => {
    const items = buildEmployeeNotificationItems(
      [
        createNotification({
          id: "open-shift:current",
          shiftSwapId: null,
          scheduleId: 10,
          occurredAtUtc: "2026-05-10T10:30:00.000Z",
        }),
      ],
      [
        createSwap({ id: 1, scheduleId: 10, createdAtUtc: "2026-05-10T08:00:00.000Z" }),
        createSwap({ id: 2, scheduleId: 10, createdAtUtc: "2026-05-10T09:00:00.000Z" }),
      ],
      [],
      [],
      TEST_NOW_MS,
    );

    expect(items[0]?.id).toBe("open-shift:2");
  });

  it("requires an authorized open snapshot and never revives accepted or removed offers", () => {
    expect(buildEmployeeNotificationItems([createNotification()], [], [], [], TEST_NOW_MS)).toEqual([]);
    expect(buildEmployeeNotificationItems([createNotification()], [createSwap({status: "accepted"})], [], [], TEST_NOW_MS)).toEqual([]);
  });

  it("reading one open shift does not mark another shift in the same schedule read", () => {
    const items = buildEmployeeNotificationItems([], [createSwap(), createSwap({id: 2})], [], [], TEST_NOW_MS);
    const read = new Set(items[0]!.readIds);
    expect(isEmployeeNotificationRead(items[0]!, read)).toBe(true);
    expect(isEmployeeNotificationRead(items[1]!, read)).toBe(false);
  });

  it("hides open shift notifications after five days", () => {
    const nowMs = Date.parse("2026-05-18T12:00:00.000Z");
    const items = buildEmployeeNotificationItems(
      [
        createNotification({
          id: "recent-live",
          shiftSwapId: 2,
          occurredAtUtc: "2026-05-14T12:00:00.000Z",
        }),
        createNotification({
          id: "expired-live",
          shiftSwapId: 3,
          occurredAtUtc: "2026-05-10T11:59:59.000Z",
        }),
      ],
      [
        createSwap({ id: 2, createdAtUtc: "2026-05-14T12:00:00.000Z" }),
        createSwap({ id: 3, createdAtUtc: "2026-05-10T11:59:59.000Z" }),
      ],
      [],
      [],
      nowMs,
    );

    expect(items.map(item => item.id)).toEqual(["open-shift:2"]);
  });

  it("marks alert and swap targets unread only for unread open shift events", () => {
    const openSwap = createSwap({ id: 4 });
    const unreadTargets = getUnreadEmployeeNotificationTargets([], [openSwap], [], [], new Set(), TEST_NOW_MS);
    const readTargets = getUnreadEmployeeNotificationTargets(
      [createNotification({ id: "open-shift:4", shiftSwapId: 4 })],
      [openSwap],
      [],
      [],
      new Set(["open-shift:4"]),
      TEST_NOW_MS,
    );

    expect(unreadTargets).toEqual({ alerts: true, availability: false, schedule: false, swap: true });
    expect(readTargets).toEqual({ alerts: false, availability: false, schedule: false, swap: false });
  });

  it("builds schedule, availability, public swap and accepted-own-swap notifications", () => {
    const schedule: EmployeeSchedule = {
      id: 21,
      containerId: 2,
      containerName: "Main container",
      shopId: 3,
      shopName: "Central shop",
      name: "June schedule",
      publishedAtUtc: "2026-05-10T10:00:00.000Z",
      year: 2026,
      month: 6,
      publicationStatus: "public",
      slots: [],
    };
    const availability: EmployeeAvailabilityGroup = {
      id: 31,
      name: "June availability",
      year: 2026,
      month: 6,
      visibleFromUtc: "2026-05-10T08:00:00.000Z",
      visibleToUtc: "2026-05-17T08:00:00.000Z",
      canSubmit: true,
      isEditLocked: false,
      slots: [],
    };
    const publicSwap = createSwap({
      id: 9,
      isManagerCreated: false,
      fromEmployeeName: "Alice Brown",
    });
    const acceptedOwnSwap = createSwap({
      id: 10,
      status: "accepted",
      isManagerCreated: false,
      isCreatedByCurrentEmployee: true,
      acceptedByEmployeeName: "Bob Stone",
      acceptedAtUtc: "2026-05-10T11:30:00.000Z",
    });

    const items = buildEmployeeNotificationItems(
      [
        createNotification({
          id: "schedule-public:21",
          kind: "schedule",
          reason: "manager-schedule-published",
          graphId: 21,
          scheduleId: 21,
          shiftSwapId: null,
        }),
        createNotification({
          id: "availability-public:31:current",
          kind: "availability",
          reason: "manager-availability-published",
          availabilityId: 31,
          graphId: null,
          scheduleId: null,
          shiftSwapId: null,
        }),
        createNotification({
          id: "swap-accepted:10",
          reason: "employee-swap-accepted",
          shiftSwapId: 10,
          occurredAtUtc: "2026-05-10T11:30:00.000Z",
        }),
      ],
      [publicSwap, acceptedOwnSwap],
      [schedule],
      [availability],
      TEST_NOW_MS,
    );

    expect(items.map(item => item.id)).toEqual([
      "swap-accepted:10",
      "schedule-public:21:2026-05-10T10:00:00.000Z",
      "swap-public:9",
      "availability-public:31:2026-05-10T08:00:00.000Z",
    ]);
    expect(items.map(item => item.title)).toEqual(expect.arrayContaining([
      "New schedule",
      "Availability is open",
      "Shift swap available",
      "Shift accepted",
    ]));

    expect(getUnreadEmployeeNotificationTargets(
      [],
      [publicSwap, acceptedOwnSwap],
      [schedule],
      [availability],
      new Set(),
      TEST_NOW_MS,
    )).toEqual({ alerts: true, availability: true, schedule: true, swap: true });
  });


  it("formats a live deletion countdown and expires all snapshot notification types", () => {
    const fiveHoursTwelveMinutes = (5 * 60 + 12) * 60 * 1000;
    const occurredAtUtc = new Date(
      TEST_NOW_MS - employeeNotificationRetentionMs + fiveHoursTwelveMinutes,
    ).toISOString();

    expect(formatEmployeeNotificationExpiry(occurredAtUtc, TEST_NOW_MS)).toBe(
      "This notification will be deleted in 5h 12m.",
    );

    const expiredSchedule: EmployeeSchedule = {
      id: 41,
      containerId: 2,
      containerName: "Main container",
      shopId: 3,
      shopName: "Central shop",
      name: "Expired schedule",
      year: 2026,
      month: 5,
      publicationStatus: "public",
      lastUpdatedAtUtc: "2026-05-02T11:59:59.000Z",
      slots: [],
    };
    const expiredAvailability: EmployeeAvailabilityGroup = {
      id: 42,
      name: "Expired availability",
      year: 2026,
      month: 5,
      visibleFromUtc: "2026-05-02T11:59:59.000Z",
      visibleToUtc: null,
      canSubmit: false,
      isEditLocked: false,
      slots: [],
    };

    expect(buildEmployeeNotificationItems(
      [],
      [],
      [expiredSchedule],
      [expiredAvailability],
      TEST_NOW_MS,
    )).toEqual([]);
  });
  it("recognizes only manager open shift realtime events", () => {
    expect(isOpenShiftPostedNotification(createNotification())).toBe(true);
    expect(isOpenShiftPostedNotification(createNotification({ reason: "manager-schedule-updated" }))).toBe(false);
    expect(isOpenShiftPostedNotification(createNotification({ kind: "schedule" }))).toBe(false);
  });
});

it.each(["en", "pl", "uk"] as const)("matches correction decision push copy in %s", language => {
  setTestLanguage(language);
  const request = {
    employeeId: 7, scheduleName: "October", year: 2026, month: 10,
    requestedFromTime: "08:00", requestedToTime: "16:00",
    createdAtUtc: "2026-09-01T08:00:00Z", reviewedAtUtc: "2026-10-19T11:00:00Z",
  };
  const approved = { ...request, id: 1, status: "approved", dayOfMonth: 2 } as ShiftCorrectionRequest;
  const rejected = { ...request, id: 2, status: "rejected", requestType: "removeShift", dayOfMonth: 3 } as ShiftCorrectionRequest;
  const items = buildEmployeeNotificationItems([], [], [], [], Date.parse(contract.nowUtc), [
    approved, rejected, { ...approved },
    { ...rejected, id: 3, status: "cancelled" },
    { ...approved, id: 4, employeeId: 8 },
    { ...rejected, id: 5, reviewedAtUtc: null },
  ], 7);
  expect(items.map(({ id, title, body }) => ({ id, title, body }))).toEqual(contract.correctionDecisions[language]);
  expect(items.every(item => item.actionPath === "/schedule" && item.tone === "schedule" && item.readIds[0] === item.id)).toBe(true);
});

 describe("notification expiration regressions", () => {
  it("expires all notification types exactly five days after the source event", () => {
    const date = new Date(TEST_NOW_MS - 5 * 86_400_000).toISOString();
    const schedule = {id: 21, name: "Schedule", year: 2026, month: 5, publishedAtUtc: date, lastUpdatedAtUtc: new Date(TEST_NOW_MS).toISOString()} as EmployeeSchedule;
    const availability = {id: 31, name: "Availability", year: 2026, month: 5, visibleFromUtc: date} as EmployeeAvailabilityGroup;
    const swaps = [createSwap({createdAtUtc: date}), createSwap({id: 2, isManagerCreated: false, createdAtUtc: date}), createSwap({id: 3, status: "accepted", isCreatedByCurrentEmployee: true, acceptedAtUtc: date})];
    expect(buildEmployeeNotificationItems([], swaps, [schedule], [availability], TEST_NOW_MS - 1)).toHaveLength(5);
    expect(buildEmployeeNotificationItems([], swaps, [schedule], [availability], TEST_NOW_MS)).toEqual([]);
    expect(getUnreadEmployeeNotificationTargets([], swaps, [schedule], [availability], new Set(), TEST_NOW_MS)).toEqual({alerts: false, schedule: false, availability: false, swap: false});
  });
  it("rejects missing and invalid dates instead of keeping notifications forever", () => {
    const schedules = [undefined, null, "invalid"].map(publishedAtUtc => ({id: 1, name: "Schedule", year: 2026, month: 5, publishedAtUtc}) as EmployeeSchedule);
    expect(buildEmployeeNotificationItems([], [], schedules, [], TEST_NOW_MS)).toEqual([]);
  });
  it("republished schedules are unread and retain their publication date after an edit", () => {
    const publishedAtUtc = new Date(TEST_NOW_MS - 1000).toISOString();
    const schedule = {id: 21, name: "Schedule", year: 2026, month: 5, publishedAtUtc, lastUpdatedAtUtc: new Date(TEST_NOW_MS).toISOString()} as EmployeeSchedule;
    const [item] = buildEmployeeNotificationItems([], [], [schedule], [], TEST_NOW_MS);
    expect(item!.occurredAtUtc).toBe(publishedAtUtc);
    expect(isEmployeeNotificationRead(item!, new Set(["schedule-public:21", "schedule-public:21:old"]))).toBe(false);
  });
 });
