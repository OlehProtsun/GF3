import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EmployeeNotificationsPage } from "./EmployeeNotificationsPage";
import { setLanguage, t } from "@shared/i18n";
import { readEmployeeNotificationIdsForAccount } from "@shared/lib/employeeNotificationReadState";

const mocks = vi.hoisted(() => ({
  schedules: [] as unknown[],
  availability: [] as unknown[],
  empty: [] as unknown[],
  sync: vi.fn(), refetch: vi.fn(),
  ui: { data: { readNotificationIds: [] as string[] }, refetch: vi.fn() },
}));
vi.mock("@app/providers/AuthProvider", () => ({useAuth: () => ({session: {employeeId: 12, userName: "worker"}})}));
vi.mock("@app/providers/PresenceProvider", () => ({useRealtime: () => ({notifications: mocks.empty})}));
vi.mock("@entities/employee-schedule", () => ({useEmployeeScheduleListQuery: () => ({data: mocks.schedules})}));
vi.mock("@entities/shift-corrections", () => ({useEmployeeCorrectionDecisionsQuery: () => ({data: mocks.empty})}));
vi.mock("@entities/shift-swaps", () => ({useEmployeeShiftSwapsQuery: () => ({data: mocks.empty})}));
vi.mock("@entities/employee-availability", () => ({useEmployeeAvailabilityListQuery: () => ({data: mocks.availability})}));
vi.mock("@entities/employee-ui-state", () => ({useEmployeeUiStateQuery: () => mocks.ui, employeeUiStateApi: {markNotificationsRead: (...args: unknown[]) => mocks.sync(...args)}}));
vi.mock("@entities/system-news", () => ({useSystemNewsQuery: () => ({data: mocks.empty}), useMarkSystemNewsReadMutation: () => ({mutate: vi.fn()}), useMarkAllSystemNewsReadMutation: () => ({mutate: vi.fn()})}));
vi.mock("@entities/communications/ui", () => ({EmployeeCommunicationDialog: () => null}));
const now = Date.parse("2026-09-19T12:00:00Z");
const published = new Date(now - 5 * 86_400_000 + 10_000).toISOString();
const id = "schedule-public:21:" + published;
beforeEach(() => {
  vi.useFakeTimers(); vi.setSystemTime(now); localStorage.clear();
  setLanguage("en");
  mocks.sync.mockReset().mockResolvedValue(undefined);
  mocks.ui.data = { readNotificationIds: [] };
  mocks.availability = [];
  mocks.schedules = [{ id: 21, name: "September", year: 2026, month: 9, publishedAtUtc: published }];
});
afterEach(() => { cleanup(); vi.useRealTimers(); setLanguage("pl"); });
it("shows a reminder on the clock tick and syncs its own ID across language changes", async () => {
  mocks.schedules = [];
  const reminder = "availability-reminder:8:1";
  mocks.availability = [{
    id: 8, name: "Central", year: 2026, month: 9, slots: [],
    visibleFromUtc: new Date(now - 7 * 86_400_000).toISOString(),
    visibleToUtc: new Date(now + 3_630_000).toISOString(),
    reminders: [{ notificationId: reminder, hours: 1, occurredAtUtc: new Date(now + 30_000).toISOString(),
      expiresAtUtc: new Date(now + 3_630_000).toISOString() }],
  }];
  render(<BrowserRouter><EmployeeNotificationsPage /></BrowserRouter>);
  expect(screen.queryByText("Availability reminder · 1h")).toBeNull();
  act(() => vi.advanceTimersByTime(30_000));
  const card = screen.getByText("Availability reminder · 1h").closest("article");
  expect(screen.getByRole("link", { name: "Open availability" })).toHaveAttribute("href", "/availability");
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "Mark as read" })));
  expect(mocks.sync).toHaveBeenCalledWith([reminder]);
  act(() => setLanguage("pl"));
  expect(screen.getByText("Przypomnienie o dostępności · 1 godz.").closest("article")).toBe(card);
  act(() => setLanguage("uk"));
  expect(screen.getByText("Нагадування про доступність · 1 год").closest("article")).toBe(card);
  expect(readEmployeeNotificationIdsForAccount("worker", 12)).toEqual(new Set([reminder]));
  act(() => vi.advanceTimersByTime(3_600_000));
  expect(screen.queryByText("Нагадування про доступність · 1 год")).toBeNull();
});

it("updates fixed notification data immediately in both directions without losing read identity", async () => {
  render(<BrowserRouter><EmployeeNotificationsPage /></BrowserRouter>);
  const card = screen.getByText("New schedule").closest("article");
  expect(screen.getByText("„September” · September 2026")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open schedule" })).toHaveAttribute("href", "/schedule");
  expect(screen.getByRole("status", { name: "1 unread" }).textContent).toBe("1");
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "Mark as read" })));
  expect(mocks.sync).toHaveBeenCalledWith([id]);
  expect(readEmployeeNotificationIdsForAccount("worker", 12)).toEqual(new Set([id]));
  act(() => setLanguage("pl"));
  expect(screen.getByText(t("New schedule")).closest("article")).toBe(card);
  expect(screen.getByText("„September” · wrzesień 2026")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: t("Open schedule") })).toHaveAttribute("href", "/schedule");
  expect(screen.getByRole("button", { name: t("Read"), exact: true })).toBeDisabled();
  expect(screen.getByRole("status", { name: "Przeczytane: 1" }).textContent).toBe("1");
  act(() => setLanguage("uk"));
  expect(screen.getByText("Новий графік").closest("article")).toBe(card);
  expect(screen.getByText("„September” · вересень 2026")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Відкрити графік" })).toHaveAttribute("href", "/schedule");
  expect(screen.getByRole("button", { name: "Прочитано", exact: true })).toBeDisabled();
  expect(screen.getByRole("status", { name: "Прочитаних: 1" }).textContent).toBe("1");
  expect(readEmployeeNotificationIdsForAccount("worker", 12)).toEqual(new Set([id]));
  act(() => setLanguage("en"));
  expect(screen.getByText("New schedule").closest("article")).toBe(card);
  expect(screen.getByText("„September” · September 2026")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open schedule" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Read", exact: true })).toBeDisabled();
  expect(readEmployeeNotificationIdsForAccount("worker", 12)).toEqual(new Set([id]));
  expect(mocks.sync).toHaveBeenCalledTimes(1);
});
