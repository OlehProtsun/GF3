import { beforeEach as beforeEnglishTest } from "vitest";
import { setLanguage as setTestLanguage } from "@shared/i18n";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { queryKeys } from "@shared/api/queryKeys";
import { writeEmployeeNotificationIdsForAccount } from "@shared/lib/employeeNotificationReadState";
import type { ShiftCorrectionRequest } from "@entities/shift-corrections";
import { BrowserRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { EmployeeWorkspaceLayout } from "./EmployeeWorkspaceLayout";

beforeEnglishTest(() => setTestLanguage("en"));

const state = vi.hoisted(() => ({
  empty: { data: [] },
  ui: { data: { readNotificationIds: [] as string[] }, refetch: vi.fn() },
  news: { data: [] as { isRead: boolean }[] | undefined },
  decisions: { data: [] as ShiftCorrectionRequest[] | undefined },
  updateBadge: vi.fn(),
}));
vi.mock("@app/providers/AuthProvider", () => ({ useAuth: () => ({ status: "authenticated", session: { role: "employee", employeeId: 1, userName: "synthetic" } }) }));
vi.mock("@app/providers/PresenceProvider", () => ({ useRealtime: () => ({ notifications: [] }) }));
vi.mock("@entities/shift-swaps", () => ({ useEmployeeShiftSwapsQuery: () => state.empty }));
vi.mock("@entities/employee-schedule", () => ({ useEmployeeScheduleListQuery: () => state.empty }));
vi.mock("@entities/employee-availability", () => ({ useEmployeeAvailabilityListQuery: () => state.empty }));
vi.mock("@entities/system-news", () => ({ useSystemNewsQuery: () => state.news }));
vi.mock("@entities/shift-corrections", () => ({ useEmployeeCorrectionDecisionsQuery: () => state.decisions }));
vi.mock("@shared/lib/pwaAppBadge", () => ({ updatePwaAppBadge: state.updateBadge }));
vi.mock("@entities/employee-ui-state", () => ({ useEmployeeUiStateQuery: () => state.ui, employeeUiStateApi: { markNotificationsRead: vi.fn() } }));
vi.mock("@entities/communications/ui", () => ({ EmployeeCommunicationDialog: () => null }));
vi.mock("./useEmployeeMotion", () => ({ useEmployeeMotion: () => {} }));

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState({}, "", "/schedule");
  state.ui.data = { readNotificationIds: [] };
  state.decisions.data = [];
  state.news.data = [];
  state.updateBadge.mockClear();
});

function workspace(queryClient = new QueryClient()) {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter><EmployeeWorkspaceLayout><div>Swap content</div></EmployeeWorkspaceLayout></BrowserRouter>
    </QueryClientProvider>
  );
}
it("keeps legal links accessible when mobile navigation is collapsed", () => {
  window.history.replaceState({}, "", "/profile");
  render(workspace());
  fireEvent.click(screen.getByRole("button", { name: "Collapse navigation" }));
  for (const [name, href] of [["Legal documents", "/legal/index.html"], ["Terms", "/legal/regulamin.html"], ["Privacy policy", "/legal/polityka-prywatnosci.html"]]) {
    const link = screen.getByRole("link", { name });
    expect(link).toHaveAttribute("href", href);
    expect(link.closest('[inert]')).toBeNull();
    expect(link).toBeVisible();
    link.focus();
    expect(link).toHaveFocus();
  }
});


it("Swap follows the visual viewport and releases its listeners on exit", () => {
  window.history.replaceState({}, "", "/swap");
  const viewport = new EventTarget(); Object.assign(viewport, { height: 640, offsetTop: 0 });
  const remove = vi.spyOn(viewport, "removeEventListener"); vi.stubGlobal("visualViewport", viewport);
  try {
    const page = render(workspace());
    const layout = screen.getByText("Swap content").closest("main")!.parentElement!.parentElement!;
    expect(layout.style.getPropertyValue("--employee-visual-height")).toBe("640px");
    Object.assign(viewport, { height: 480, offsetTop: 25 }); viewport.dispatchEvent(new Event("resize"));
    expect(layout.style.getPropertyValue("--employee-visual-height")).toBe("480px");
    expect(layout.style.getPropertyValue("--employee-visual-top")).toBe("25px");
    page.unmount();
    expect(remove).toHaveBeenCalledWith("resize", expect.any(Function));
    expect(remove).toHaveBeenCalledWith("scroll", expect.any(Function));
    expect(layout.style.getPropertyValue("--employee-visual-height")).toBe("");
  } finally { vi.unstubAllGlobals(); }
});

it("publishes a complete Inbox and News count as read state and queries update", () => {
  const correction = {
    employeeId: 1, scheduleName: "Schedule", year: 2026, month: 12, dayOfMonth: 10,
    id: 1, status: "approved", reviewedAtUtc: new Date().toISOString(),
  } as ShiftCorrectionRequest;
  state.decisions.data = undefined;
  state.news.data = [{ isRead: false }, { isRead: false }, { isRead: true }];
  state.ui.data = { readNotificationIds: ["correction-approved:3"] };
  const queryClient = new QueryClient();
  const view = render(workspace(queryClient));
  expect(state.updateBadge).not.toHaveBeenCalled();

  state.decisions.data = [
    correction, { ...correction }, { ...correction, id: 2 },
    { ...correction, id: 3 },
    { ...correction, id: 4, employeeId: 2 },
    { ...correction, id: 5, reviewedAtUtc: new Date(Date.now() - 6 * 86_400_000).toISOString() },
  ];
  view.rerender(workspace(queryClient));
  expect(state.updateBadge.mock.calls).toEqual([[4]]);

  act(() => writeEmployeeNotificationIdsForAccount("synthetic", 1, new Set(["correction-approved:1"])));
  expect(state.updateBadge).toHaveBeenLastCalledWith(3);

  state.news.data = [{ isRead: true }, { isRead: false }, { isRead: true }];
  view.rerender(workspace(queryClient));
  expect(state.updateBadge).toHaveBeenLastCalledWith(2);

  state.ui.data = { readNotificationIds: ["correction-approved:1", "correction-approved:2", "correction-approved:3"] };
  view.rerender(workspace(queryClient));
  expect(state.updateBadge).toHaveBeenLastCalledWith(1);

  state.news.data = state.news.data.map(item => ({ ...item, isRead: true }));
  view.rerender(workspace(queryClient));
  expect(state.updateBadge.mock.calls).toEqual([[4], [3], [2], [1], [0]]);
});

it("refreshes notification sources when the app returns to the foreground", () => {
  const queryClient = new QueryClient();
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  state.news.data = [{ isRead: false }];
  render(workspace(queryClient));
  fireEvent(document, new Event("visibilitychange"));

  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.shiftSwaps.employeeCorrectionHistory() });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.employeeUiState.current() });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.systemNews.visible() });
  expect(state.updateBadge.mock.calls).toEqual([[1]]);
});
