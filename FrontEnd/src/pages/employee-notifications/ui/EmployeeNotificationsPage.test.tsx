import { beforeEach as beforeEnglishTest } from "vitest";
import { setLanguage as setTestLanguage } from "@shared/i18n";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EmployeeNotificationsPage } from "./EmployeeNotificationsPage";
import { EmployeeWorkspaceLayout } from "@app/layouts/employee-workspace-layout/EmployeeWorkspaceLayout";
import { writeEmployeeNotificationIdsForAccount } from "@shared/lib/employeeNotificationReadState";
import styles from "./EmployeeNotificationsPage.module.css";

beforeEnglishTest(() => setTestLanguage("en"));

const mocks = vi.hoisted(() => ({
  schedules: [] as unknown[],
  corrections: [] as unknown[],
  news: [] as { id: number; title: string; createdAtUtc: string; isRead: boolean }[],
  markAllNews: vi.fn(),
  updateBadge: vi.fn(),
  sync: vi.fn(), refetch: vi.fn(),
  ui: { data: { readNotificationIds: [] as string[] }, refetch: vi.fn() },
}));
vi.mock("@app/providers/AuthProvider", () => ({useAuth: () => ({status: "authenticated", session: {role: "employee", employeeId: 12, userName: "worker"}})}));
vi.mock("@app/providers/PresenceProvider", () => ({useRealtime: () => ({notifications: []})}));
vi.mock("@entities/employee-schedule", () => ({useEmployeeScheduleListQuery: () => ({data: mocks.schedules})}));
vi.mock("@entities/shift-corrections", () => ({useEmployeeCorrectionDecisionsQuery: () => ({data: mocks.corrections})}));
vi.mock("@entities/shift-swaps", () => ({useEmployeeShiftSwapsQuery: () => ({data: []})}));
vi.mock("@entities/employee-availability", () => ({useEmployeeAvailabilityListQuery: () => ({data: []})}));
vi.mock("@entities/employee-ui-state", () => ({useEmployeeUiStateQuery: () => mocks.ui, employeeUiStateApi: {markNotificationsRead: (...args: unknown[]) => mocks.sync(...args)}}));
vi.mock("@entities/system-news", () => ({useSystemNewsQuery: () => ({data: mocks.news}), useMarkSystemNewsReadMutation: () => ({mutate: vi.fn()}), useMarkAllSystemNewsReadMutation: () => ({mutate: mocks.markAllNews})}));
vi.mock("@shared/lib/pwaAppBadge", () => ({ updatePwaAppBadge: mocks.updateBadge }));
vi.mock("@entities/communications/ui", () => ({EmployeeCommunicationDialog: () => null}));
const now = Date.parse("2026-09-19T12:00:00Z");
const published = new Date(now - 5 * 86_400_000 + 10_000).toISOString();
const id = "schedule-public:21:" + published;
beforeEach(() => {
  vi.useFakeTimers(); vi.setSystemTime(now); localStorage.clear();
  mocks.sync.mockReset().mockResolvedValue(undefined);
  mocks.ui.data = {readNotificationIds: []};
  mocks.news = [];
  mocks.corrections = [];
  mocks.markAllNews.mockClear();
  mocks.updateBadge.mockClear();
  mocks.schedules = [{id: 21, name: "September", year: 2026, month: 9, publishedAtUtc: published}];
});
afterEach(() => {cleanup(); vi.useRealTimers();});
const queryClient = new QueryClient();
const workspace = () => (
  <QueryClientProvider client={queryClient}>
    <BrowserRouter><EmployeeWorkspaceLayout><EmployeeNotificationsPage /></EmployeeWorkspaceLayout></BrowserRouter>
  </QueryClientProvider>
);
const show = () => render(workspace());
it("links a correction decision to the schedule and stores the shared push ID when read", async () => {
  mocks.schedules = [];
  mocks.corrections = [{
    id: 4, employeeId: 12, status: "approved", scheduleName: "September", year: 2026, month: 9, dayOfMonth: 18,
    reviewedAtUtc: published, requestedFromTime: "08:00", requestedToTime: "12:00",
  }];
  show();
  expect(screen.getByText("Correction approved")).toBeVisible();
  expect(screen.getByRole("link", { name: "Open schedule" })).toHaveAttribute("href", "/schedule");
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "Mark as read" })));
  expect(mocks.sync).toHaveBeenCalledWith(["correction-approved:4"]);
  expect(mocks.updateBadge.mock.calls).toEqual([[1], [0]]);
});
it.each([[1, "1"], [12, "12"]])("shows a compact visual count for %i unread items", (count, countText) => {
  mocks.schedules = Array.from({ length: count }, (_, index) => ({ id: index + 1, name: `Schedule ${index}`, year: 2026, month: 9, publishedAtUtc: published }));
  show();
  const badge = screen.getByRole("status", { name: `${count} unread` });
  expect(badge.textContent).toBe(countText);
  expect(badge).toHaveClass(styles.countBadgeUnread);
  fireEvent.click(screen.getByRole("tab", { name: "News" }));
  expect(screen.getByRole("status", { name: "0 read" })).not.toHaveClass(styles.countBadgeUnread);
  fireEvent.click(screen.getByRole("tab", { name: /Inbox/ }));
  expect(screen.getByRole("status", { name: `${count} unread` }).textContent).toBe(countText);
});
it("caps the News badge while announcing the actual unread and read totals", () => {
  mocks.news = Array.from({ length: 100 }, (_, index) => ({ id: index + 1, title: `News ${index}`, createdAtUtc: published, isRead: false }));
  const { rerender } = show();
  fireEvent.click(screen.getByRole("tab", { name: /News/ }));
  const badge = screen.getByRole("status", { name: "100 unread" });
  expect(badge.textContent).toBe("99+");
  expect(badge).toHaveClass(styles.countBadgeUnread);
  fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
  expect(mocks.markAllNews).toHaveBeenCalledOnce();
  mocks.news = mocks.news.map(item => ({ ...item, isRead: true }));
  rerender(workspace());
  expect(screen.getByRole("status", { name: "100 read" }).textContent).toBe("99+");
  expect(mocks.updateBadge.mock.calls).toEqual([[101], [1]]);
  expect(badge).not.toHaveClass(styles.countBadgeUnread);
});
it("expires the card and navigation indicators without reloading", () => {
  show();
  expect(screen.getByText("New schedule")).toBeInTheDocument();
  expect(screen.getByRole("link", {name: "Notifications, new updates"})).toBeInTheDocument();
  act(() => vi.advanceTimersByTime(30_000));
  expect(screen.queryByText("New schedule")).not.toBeInTheDocument();
  expect(screen.queryByRole("link", {name: "Notifications, new updates"})).not.toBeInTheDocument();
  expect(screen.getByText("No notifications yet")).toBeInTheDocument();
  expect(screen.getByRole("status", { name: "0 read" }).textContent).toBe("0");
  expect(mocks.updateBadge.mock.calls).toEqual([[1], [0]]);
});
it("marks a card read and clears navigation indicators", async () => {
  show();
  await act(async () => fireEvent.click(screen.getByRole("button", {name: "Mark as read"})));
  expect(mocks.sync).toHaveBeenCalledWith([id]);
  expect(screen.getByRole("button", {name: "Read"})).toBeDisabled();
  expect(screen.getByRole("status", { name: "1 read" })).not.toHaveClass(styles.countBadgeUnread);
  expect(screen.queryByRole("link", {name: "Notifications, new updates"})).not.toBeInTheDocument();
});
it("updates the inbox after read state changes in another surface", () => {
  show();
  act(() => writeEmployeeNotificationIdsForAccount("worker", 12, new Set([id])));
  expect(screen.getByRole("button", {name: "Read"})).toBeDisabled();
});
it("shows synchronization failures instead of silently losing server state", async () => {
  mocks.sync.mockRejectedValue(new Error("offline"));
  show();
  await act(async () => fireEvent.click(screen.getByRole("button", {name: "Mark all read"})));
  expect(screen.getByText("offline")).toBeInTheDocument();
});

it("honors server read state even when browser storage is blocked", () => {
  mocks.ui.data = {readNotificationIds: [id]};
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {throw new Error("blocked");});
  try {
    show();
    expect(screen.getByRole("button", {name: "Read"})).toBeDisabled();
    expect(screen.queryByRole("link", {name: "Notifications, new updates"})).not.toBeInTheDocument();
  } finally {spy.mockRestore();}
});
