import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider, useAuth } from "./AuthProvider";
import { ApiError, getAuthAccessToken, request, setAuthAccessToken } from "@shared/api/httpClient";

const api = vi.hoisted(() => ({ session: vi.fn(), login: vi.fn(), logout: vi.fn() }));
vi.mock("@entities/auth", () => ({ authApi: api }));
const updateBadge = vi.hoisted(() => vi.fn());
vi.mock("@shared/lib/pwaAppBadge", () => ({ updatePwaAppBadge: updateBadge }));
const push = vi.hoisted(() => ({ syncPushSubscription: vi.fn(), disableForDevice: vi.fn() }));
vi.mock("@entities/employee-push/lib/pushSubscription", () => push);
const session = { role: "employee" as const, userName: "worker", displayName: "Worker", employeeId: 1, managerId: null };
function Harness() {
  const auth = useAuth();
  return <><output>{auth.status}</output><button onClick={() => void auth.login({ username: "worker", password: "123456" })}>login</button><button onClick={() => void auth.logout()}>logout</button></>;
}
beforeEach(() => {
  vi.clearAllMocks();
  push.syncPushSubscription.mockResolvedValue(undefined);
  push.disableForDevice.mockResolvedValue(undefined);
  window.localStorage.clear();
  window.sessionStorage.clear();
  setAuthAccessToken(null);
  api.login.mockResolvedValue({ session, accessToken: "token", expiresAtUtc: "" });
  api.logout.mockResolvedValue(undefined);
  api.session.mockResolvedValue(session);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); setAuthAccessToken(null); });

describe("authentication lifecycle", () => {
  it("syncs a restored employee and invalidates its push work on direct account switch", async () => {
    window.localStorage.setItem("gf3.auth.access-token", "a-token");
    render(<AuthProvider><Harness /></AuthProvider>);
    await waitFor(() => expect(push.syncPushSubscription).toHaveBeenCalledOnce());
    expect(updateBadge).not.toHaveBeenCalled();
    const [employeeId, signal, isCurrent] = push.syncPushSubscription.mock.calls[0];
    expect(employeeId).toBe(1);
    expect(isCurrent()).toBe(true);
    api.login.mockResolvedValueOnce({ session: { ...session, employeeId: 2 }, accessToken: "b-token" });
    fireEvent.click(screen.getByText("login"));
    await waitFor(() => expect(push.syncPushSubscription).toHaveBeenCalledTimes(2));
    expect(signal.aborted).toBe(true);
    expect(isCurrent()).toBe(false);
    expect(push.syncPushSubscription.mock.calls[1][0]).toBe(2);
    expect(updateBadge.mock.calls).toEqual([[0]]);
  });

  it("aborts push sync before cleanup and protects a new login from slow cleanup", async () => {
    let finish!: () => void;
    let logoutIsCurrent!: () => boolean;
    push.disableForDevice.mockImplementationOnce((isCurrent: () => boolean) => {
      logoutIsCurrent = isCurrent;
      return new Promise<void>(resolve => { finish = resolve; });
    });
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await waitFor(() => expect(push.syncPushSubscription).toHaveBeenCalledOnce());
    fireEvent.click(screen.getByText("logout"));
    expect(push.syncPushSubscription.mock.calls[0][1].aborted).toBe(true);
    expect(logoutIsCurrent()).toBe(true);
    api.login.mockResolvedValueOnce({ session, accessToken: "new-token" });
    fireEvent.click(screen.getByText("login"));
    await waitFor(() => expect(push.syncPushSubscription).toHaveBeenCalledTimes(2));
    expect(logoutIsCurrent()).toBe(false);
    await act(async () => finish());
    expect(getAuthAccessToken()).toBe("new-token");
    expect(api.logout).not.toHaveBeenCalled();
  });
  it("clears the signed-out manager session without unrelated storage changes", async () => {
    api.login.mockResolvedValueOnce({ session: { ...session, role: "manager", managerId: 7 }, accessToken: "token" });
    window.sessionStorage.setItem("gf3:graph-drafts:7:1", "draft");
    window.sessionStorage.setItem("gf3:graph-drafts:7:2", "draft");
    window.sessionStorage.setItem("gf3:graph-drafts:70:1", "other draft");
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    fireEvent.click(screen.getByText("logout"));
    await screen.findByText("unauthenticated");
    expect(window.sessionStorage.getItem("gf3:graph-drafts:7:1")).toBe("draft");
    expect(window.sessionStorage.getItem("gf3:graph-drafts:7:2")).toBe("draft");
    expect(window.sessionStorage.getItem("gf3:graph-drafts:70:1")).toBe("other draft");
  });

  it("clears credentials and session after a protected request returns 401", async () => {
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    // The test expires a session after its passive subscription effect has started.
    await waitFor(() => expect(push.syncPushSubscription).toHaveBeenCalledOnce());
    updateBadge.mockClear();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ detail: "Expired" }, { status: 401 }));
    await act(async () => { await expect(request("employee-profile/me")).rejects.toBeInstanceOf(ApiError); });
    await screen.findByText("unauthenticated");
    expect(updateBadge.mock.calls).toEqual([[0]]);
    expect(push.syncPushSubscription).toHaveBeenCalledOnce();
    expect(getAuthAccessToken()).toBeNull();
    expect(window.localStorage.getItem("gf3.auth.access-token")).toBeNull();
  });

  it("logs out immediately and a delayed logout cannot clear a newer login", async () => {
    let finish!: () => void;
    api.logout.mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve; }));
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    updateBadge.mockClear();
    fireEvent.click(screen.getByText("logout"));
    await screen.findByText("unauthenticated");
    expect(updateBadge.mock.calls).toEqual([[0]]);
    expect(window.localStorage.getItem("gf3.auth.access-token")).toBeNull();
    expect(getAuthAccessToken()).toBeNull();
    api.login.mockResolvedValueOnce({ session, accessToken: "new-token" });
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    await act(async () => { finish(); });
    expect(getAuthAccessToken()).toBe("new-token");
    expect(screen.getByText("authenticated")).toBeInTheDocument();
  });

  it("finishes local logout even when the server is offline", async () => {
    api.logout.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    fireEvent.click(screen.getByText("logout"));
    await screen.findByText("unauthenticated");
    expect(getAuthAccessToken()).toBeNull();
    expect(window.localStorage.getItem("gf3.auth.access-token")).toBeNull();
  });

  it("supports login and logout when all storage operations fail", async () => {
    for (const operation of ["getItem", "setItem", "removeItem"] as const) {
      vi.spyOn(Storage.prototype, operation).mockImplementation(() => { throw new Error("storage blocked"); });
    }
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    expect(getAuthAccessToken()).toBe("token");
    fireEvent.click(screen.getByText("logout"));
    await screen.findByText("unauthenticated");
    expect(getAuthAccessToken()).toBeNull();
  });

  it("clears in-memory credentials when another tab logs out", async () => {
    render(<AuthProvider><Harness /></AuthProvider>);
    await screen.findByText("unauthenticated");
    fireEvent.click(screen.getByText("login"));
    await screen.findByText("authenticated");
    act(() => window.dispatchEvent(new StorageEvent("storage", { key: "gf3.auth.access-token", newValue: null })));
    await screen.findByText("unauthenticated");
    expect(getAuthAccessToken()).toBeNull();
  });

  it("does not restore a stale bootstrap response after logout", async () => {
    let finish!: (value: typeof session) => void;
    window.localStorage.setItem("gf3.auth.access-token", "token");
    api.session.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    render(<AuthProvider><Harness /></AuthProvider>);
    await waitFor(() => expect(finish).toBeDefined());
    fireEvent.click(screen.getByText("logout"));
    await screen.findByText("unauthenticated");
    await act(async () => { finish(session); });
    expect(screen.getByText("unauthenticated")).toBeInTheDocument();
  });
});
