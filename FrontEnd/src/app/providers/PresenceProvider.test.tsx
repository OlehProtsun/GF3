import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PresenceProvider, useManagerEditLocks, useRealtime, type ManagerEditLockState } from "./PresenceProvider";
import { queryKeys } from "@shared/api/queryKeys";
import { setAuthAccessToken } from "@shared/api/httpClient";
import { beginGraphSaveTraffic, finishGraphSaveTraffic } from "@shared/api/graphSaveTraffic";

const realtime = vi.hoisted(() => ({ handlers: new Map<string, (update: unknown) => void>(), invocations: vi.fn(), snapshots: vi.fn(),
  start: vi.fn(), stop: vi.fn(), analytics: vi.fn(), reconnected: null as (() => void) | null }));
const session = { role: "manager", managerId: 3, employeeId: undefined as number | undefined, userName: "chief", workspaceMode: "pc", isSystemManager: false };
vi.mock("@app/providers/AuthProvider", () => ({
  useAuth: () => ({ status: "authenticated", session, logout: vi.fn() }),
}));
vi.mock("@microsoft/signalr", () => ({
  HubConnectionState: { Connected: "connected" },
  LogLevel: { Warning: 3, Error: 4 },
  HubConnectionBuilder: class {
    withUrl() { return this; }
    withAutomaticReconnect() { return this; }
    configureLogging() { return this; }
    build() {
      realtime.reconnected = null;
      return {
        state: "connected",
        on: (name: string, handler: (update: unknown) => void) => realtime.handlers.set(name, handler),
        off: (name: string) => realtime.handlers.delete(name),
        onreconnecting: vi.fn(),
        onclose: vi.fn(),
        onreconnected: (handler: () => void) => { realtime.reconnected = handler; },
        start: async () => { realtime.start(); },
        stop: async () => { realtime.stop(); },
        invoke: async (method: string, ...args: unknown[]) => {
          if (method === "GetActiveScheduleEditLocks") return realtime.snapshots();
          if (method === "SetManagerEditLocks") return realtime.invocations(args[0]);
          if (method === "RecordAppVisit" || method === "RecordForegroundActivity") realtime.analytics(method, ...args);
          return [];
        },
      };
    }
  },
}));

beforeEach(() => { session.role = "manager"; session.employeeId = undefined; session.workspaceMode = "pc"; session.isSystemManager = false; realtime.handlers.clear(); realtime.invocations.mockReset().mockResolvedValue([]); realtime.snapshots.mockReset().mockResolvedValue({ sequence: 0, states: [] }); realtime.start.mockClear(); realtime.stop.mockClear(); realtime.analytics.mockClear(); realtime.reconnected = null; setAuthAccessToken("old-token"); });
afterEach(() => { cleanup(); vi.useRealTimers(); setAuthAccessToken(null); });

function scheduleLock(sequence: number, managerId: number | null, graphId = 34): ManagerEditLockState {
  return {
    resourceType: "schedule", resourceId: "7:" + graphId, containerId: 7, graphId,
    isLocked: managerId !== null, lockedByManagerId: managerId,
    changedAtUtc: "2026-11-09T10:00:00Z", sequence,
  };
}

test("records one authenticated app visit without resending it on reconnect or synthetic input", async () => {
  render(<QueryClientProvider client={new QueryClient()}><PresenceProvider><button type="button">Example</button></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.analytics).toHaveBeenCalledExactlyOnceWith("RecordAppVisit"));
  await act(async () => { realtime.reconnected?.(); });
  fireEvent.keyDown(screen.getByRole("button", { name: "Example" }), { key: "Enter" });
  expect(realtime.analytics).toHaveBeenCalledExactlyOnceWith("RecordAppVisit");
});

test("scopes workflow log refreshes to the system manager's History and analytics cache", async () => {
  session.isSystemManager = true;
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  client.setQueryData(queryKeys.workflowLogs.list(), []);
  render(<QueryClientProvider client={client}><PresenceProvider>Example</PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.handlers.has("WorkflowLogCreated")).toBe(true));
  invalidate.mockClear();
  act(() => realtime.handlers.get("ManagerDataChanged")!({ resourceType: "workflow-logs", reason: "visit-recorded" }));
  expect(invalidate).toHaveBeenCalledExactlyOnceWith({ queryKey: queryKeys.workflowLogs.all });
  invalidate.mockClear();
  act(() => realtime.handlers.get("WorkflowLogCreated")!({ id: 8, actorRole: "employee", actorName: "Example", action: "Opened platform" }));
  expect(invalidate).toHaveBeenCalledExactlyOnceWith({ queryKey: queryKeys.workflowLogs.analyticsAll, refetchType: "none" });
});

test("reconciles delayed transitions against the snapshot and retains unlock ordering", async () => {
  let completeSnapshot!: (snapshot: { sequence: number; states: ManagerEditLockState[] }) => void;
  realtime.snapshots.mockReturnValue(new Promise(resolve => { completeSnapshot = resolve; }));
  function Locks() {
    const { scheduleLocks } = useRealtime();
    return <output>{scheduleLocks ? [...scheduleLocks.values()].map(state => state.lockedByManagerId).join(",") || "unlocked" : "loading"}</output>;
  }
  render(<QueryClientProvider client={new QueryClient()}><PresenceProvider><Locks /></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.snapshots).toHaveBeenCalledOnce());
  const emit = realtime.handlers.get("ManagerEditLockChanged")!;
  act(() => emit(scheduleLock(3, null)));
  await act(async () => completeSnapshot({ sequence: 4, states: [scheduleLock(4, 20)] }));
  expect(screen.getByText("20")).toBeVisible();

  act(() => emit(scheduleLock(2, 10, 35)));
  expect(screen.getByText("20")).toBeVisible();
  act(() => emit(scheduleLock(6, null)));
  act(() => emit(scheduleLock(5, 10)));
  expect(screen.getByText("unlocked")).toBeVisible();
  act(() => emit(scheduleLock(7, 30)));
  act(() => emit(scheduleLock(6, null)));
  expect(screen.getByText("30")).toBeVisible();
});

test("does not grant ownership from an acknowledgement superseded by a realtime owner", async () => {
  const target = scheduleLock(1, 3);
  let completeAcquisition!: (states: ManagerEditLockState[]) => void;
  realtime.invocations.mockReturnValue(new Promise(resolve => { completeAcquisition = resolve; }));
  function Locks() {
    const { hasAcknowledgedLocks, isCheckingLocks } = useManagerEditLocks([target]);
    return <output>{hasAcknowledgedLocks ? "owned" : isCheckingLocks ? "checking" : "blocked"}</output>;
  }
  render(<QueryClientProvider client={new QueryClient()}><PresenceProvider><Locks /></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.invocations).toHaveBeenCalled());
  act(() => realtime.handlers.get("ManagerEditLockChanged")!(scheduleLock(2, 20)));
  await act(async () => completeAcquisition([target]));
  expect(screen.getByText("blocked")).toBeVisible();
});

function scheduleBurst(graphId: number, reason = "manager-schedule-style-updated") {
  const update = { containerId: 7, graphId, reason, changedAtUtc: "2026-11-09T10:00:00Z" };
  realtime.handlers.get("ScheduleChanged")!(update);
  realtime.handlers.get("ManagerDataChanged")!({ ...update, resourceType: "schedule" });
  realtime.handlers.get("ShiftSwapsChanged")!(update);
}

test("coalesces three streams and distinct graphs into one exact refresh group", async () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  session.role = "employee"; session.employeeId = 1;
  function Notifications() {
    const { notifications } = useRealtime();
    return <output>{notifications.map(item => item.reason).join(",")}</output>;
  }
  const view = render(<QueryClientProvider client={client}><PresenceProvider><Notifications /></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.handlers.has("ScheduleChanged")).toBe(true));
  invalidate.mockClear();
  vi.useFakeTimers();
  act(() => { scheduleBurst(34); scheduleBurst(36, "manager-schedule-published"); });
  expect(screen.getByText("manager-schedule-published")).toBeVisible();
  act(() => vi.advanceTimersByTime(299));
  expect(invalidate.mock.calls.map(([value]) => value.queryKey)).toEqual([queryKeys.home.navBadges(), queryKeys.home.navBadges()]);
  act(() => vi.advanceTimersByTime(1));
  const filters = invalidate.mock.calls.map(([value]) => value);
  expect(filters.filter(value => JSON.stringify(value.queryKey) === JSON.stringify(queryKeys.containers.graphs(7)))).toEqual([
    { queryKey: queryKeys.containers.graphs(7), exact: true },
  ]);
  for (const id of [34, 36]) expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.containers.graphSlots(7, id), exact: true });
  expect(filters.filter(value => JSON.stringify(value.queryKey) === JSON.stringify(queryKeys.home.navBadges()))).toHaveLength(3);
  expect(invalidate).not.toHaveBeenCalledWith({ queryKey: queryKeys.containers.all });
  invalidate.mockClear();
  act(() => scheduleBurst(42));
  invalidate.mockClear();
  view.unmount();
  act(() => vi.advanceTimersByTime(300));
  expect(invalidate).not.toHaveBeenCalled();
});

test("refreshes dock badges for Urlop, non-graph swaps and reconnects", async () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(<QueryClientProvider client={client}><PresenceProvider><span>workspace</span></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.handlers.has("ManagerDataChanged")).toBe(true));
  for (const emit of [
    () => realtime.handlers.get("ManagerDataChanged")!({ resourceType: "urlop", reason: "urlop-approved" }),
    () => realtime.handlers.get("ShiftSwapsChanged")!({ reason: "approval-rejected" }),
    () => realtime.reconnected!(),
  ]) {
    invalidate.mockClear(); act(emit);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.home.navBadges() });
  }
});

test.each(["employee-swap-overdue", "employee-swap-cancelled"])("refreshes persisted swap and schedule data after %s", async reason => {
  session.role = "employee";
  session.employeeId = 12;
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  function Notifications() {
    const { notifications } = useRealtime();
    return <output aria-label="Transient notifications">{notifications.length}</output>;
  }

  render(<QueryClientProvider client={client}><PresenceProvider><Notifications /></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.handlers.has("ShiftSwapsChanged")).toBe(true));
  invalidate.mockClear();
  act(() => realtime.handlers.get("ShiftSwapsChanged")!({
    reason, containerId: 7, graphId: 34, scheduleId: 34, shiftSwapId: 10, changedAtUtc: "2026-11-09T10:00:00Z",
  }));
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.shiftSwaps.all });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.employeeSchedules.all });
  expect(screen.getByLabelText("Transient notifications")).toHaveTextContent("0");
});

test("delivers note invalidation only in PC workspace and detaches handlers on mode exchange", async () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const workspace = () => <QueryClientProvider client={client}><PresenceProvider><span>workspace</span></PresenceProvider></QueryClientProvider>;
  const view = render(workspace());
  await waitFor(() => expect(realtime.handlers.has("ManagerDataChanged")).toBe(true));
  const update = { resourceType: "manager-notepad", reason: "edit-session-started", resourceId: null };
  const previous = realtime.handlers.get("ManagerDataChanged")!;
  invalidate.mockClear();
  act(() => previous(update));
  expect(invalidate).toHaveBeenCalledExactlyOnceWith({ queryKey: queryKeys.managerNotepad.current() });
  session.workspaceMode = "phone";
  setAuthAccessToken("phone-token");
  view.rerender(workspace());
  await waitFor(() => expect(realtime.stop).toHaveBeenCalled());
  expect(realtime.handlers.has("ManagerDataChanged")).toBe(false);
  expect(realtime.reconnected).toBeNull();
  invalidate.mockClear();
  act(() => previous(update));
  expect(invalidate).not.toHaveBeenCalled();
  session.role = "employee";
  session.employeeId = 12;
  setAuthAccessToken("employee-token");
  view.rerender(workspace());
  await waitFor(() => expect(realtime.handlers.has("ManagerDataChanged")).toBe(true));
  invalidate.mockClear();
  act(() => realtime.handlers.get("ManagerDataChanged")!(update));
  expect(invalidate).not.toHaveBeenCalled();
});

test("defers save-related events and keeps confirmed cache data on gate exit", async () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(<QueryClientProvider client={client}><PresenceProvider><span>workspace</span></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(invalidate).toHaveBeenCalled());
  invalidate.mockClear();
  beginGraphSaveTraffic(client, 7);
  act(() => scheduleBurst(34));
  expect(invalidate.mock.calls.map(([value]) => value.queryKey)).toEqual([queryKeys.home.navBadges()]);
  const key = queryKeys.containers.graphById(7, 34);
  client.setQueryData(key, "confirmed");
  await finishGraphSaveTraffic(client, 7, []);
  expect(invalidate).toHaveBeenCalledWith({ queryKey: key, exact: true, refetchType: "none" });
  expect(client.getQueryState(key)).toEqual({ data: "confirmed", updatedAt: 0 });
});

test("employees receive manual-offer notifications but never subscribe to workflow logs, even during a save", async () => {
  session.role = "employee";
  session.employeeId = 1;
  function Notifications() {
    const { notifications } = useRealtime();
    return <output>{notifications.map(item => item.reason).join(",")}</output>;
  }
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  client.setQueryData(queryKeys.workflowLogs.list(), []);
  render(<QueryClientProvider client={client}><PresenceProvider><Notifications /></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(realtime.handlers.has("ShiftSwapsChanged")).toBe(true));
  expect(realtime.handlers.has("WorkflowLogCreated")).toBe(false);
  beginGraphSaveTraffic(client, 7);
  const entry = { id: 5, occurredAtUtc: "2026-11-09T10:00:00Z", actorRole: "manager", actorName: "Manager", action: "Edited schedule" };
  act(() => {
    realtime.handlers.get("ShiftSwapsChanged")!({ containerId: 7, graphId: 34, shiftSwapId: 10,
      reason: "manager-manual-shift-offer-created", changedAtUtc: entry.occurredAtUtc });
  });
  expect(client.getQueryState(queryKeys.workflowLogs.list()).data).toEqual([]);
  expect(screen.getByText("manager-manual-shift-offer-created")).toBeVisible();
  expect(invalidate.mock.calls.map(([value]) => value.queryKey)).toEqual([queryKeys.home.navBadges()]);
  await finishGraphSaveTraffic(client, 7, []);
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.shiftSwaps.all, exact: false, refetchType: "none" });
});

test("defers own profile realtime refresh until replacement credentials arrive, while preserving other updates", async () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(<QueryClientProvider client={client}><PresenceProvider><span>workspace</span></PresenceProvider></QueryClientProvider>);
  await waitFor(() => expect(invalidate).toHaveBeenCalled());
  invalidate.mockClear();
  client.setQueryData(queryKeys.managerProfile.updating(), true);
  const update = { resourceType: "manager-profile", resourceId: "3", reason: "manager-profile-updated" };
  act(() => realtime.handlers.get("ManagerDataChanged")!(update));
  expect(invalidate).not.toHaveBeenCalled();
  act(() => realtime.handlers.get("ManagerDataChanged")!({ ...update, resourceId: "4" }));
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.managerProfile.list() });
  invalidate.mockClear();
  client.setQueryData(queryKeys.managerProfile.updating(), false);
  act(() => realtime.handlers.get("ManagerDataChanged")!(update));
  expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.managerProfile.me() });
});
test("choose mode never starts SignalR", () => {
 session.workspaceMode = "choose";
 render(<QueryClientProvider client={new QueryClient()}><PresenceProvider><span>workspace</span></PresenceProvider></QueryClientProvider>);
 expect(realtime.start).not.toHaveBeenCalled();
});
test("PC refreshes both presence lists on start and reconnect", async () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(<QueryClientProvider client={client}><PresenceProvider><span>workspace</span></PresenceProvider></QueryClientProvider>);
  const lists = () => {
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.employees.all });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.managerProfile.list() });
  };
  await waitFor(lists);
  invalidate.mockClear();
  act(() => realtime.reconnected?.());
  lists();
});
test("leaving PC releases the connection, phone setters are inert and old lock targets are not republished", async () => {
  function Locks() { const { setManagerEditLocks } = useRealtime(); return <button onClick={() => void setManagerEditLocks([{ resourceType: "employee", resourceId: "2" }])}>lock</button>; }
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const element = () => <QueryClientProvider client={client}><PresenceProvider><Locks /></PresenceProvider></QueryClientProvider>;
  const view = render(element()); await waitFor(() => expect(realtime.handlers.size).toBeGreaterThan(0));
  fireEvent.click(screen.getByText("lock")); await waitFor(() => expect(realtime.invocations).toHaveBeenCalledWith([{ resourceType: "employee", resourceId: "2" }]));
  invalidate.mockClear();
  session.workspaceMode = "phone"; view.rerender(element());
  await waitFor(() => expect(realtime.start).toHaveBeenCalledTimes(2));
  expect(realtime.stop).toHaveBeenCalledOnce();
  expect([...realtime.handlers.keys()]).toEqual(["SessionRevoked"]);
  expect(realtime.reconnected).toBeNull();
  expect(invalidate).not.toHaveBeenCalled();
  realtime.invocations.mockClear();
  fireEvent.click(screen.getByText("lock")); expect(realtime.invocations).not.toHaveBeenCalled();
  realtime.snapshots.mockClear();
  session.workspaceMode = "pc"; view.rerender(element()); await waitFor(() => expect(realtime.snapshots).toHaveBeenCalledOnce());
  expect(realtime.invocations.mock.calls.every(([locks]) => locks.length === 0)).toBe(true);
});
