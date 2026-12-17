import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { BrowserRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { initializePwaInstall } from "@shared/lib/pwaInstall";
import { EmployeePwaInstallDialog } from "./EmployeePwaInstallDialog";

vi.mock("@app/providers/AuthProvider", () => ({
  useAuth: () => ({ status: "authenticated", session: { role: "employee" } }),
}));

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  sessionStorage.clear();
});

test("browser offers the internal install page and closes on standalone launch", () => {
  setLanguage("en");
  const media = Object.assign(new EventTarget(), { matches: false });
  vi.stubGlobal("matchMedia", () => media);
  render(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  expect(screen.getByRole("dialog", { name: "Add GF to your home screen" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Install" })).toBeInTheDocument();
  act(() => { media.matches = true; media.dispatchEvent(new Event("change")); });
  expect(screen.queryByRole("dialog")).toBeNull();
});

function offerAndroidInstall(prompt: () => Promise<unknown>) {
  vi.stubGlobal("navigator", { userAgent: "Mozilla/5.0 (Linux; Android 15)" });
  initializePwaInstall();
  window.dispatchEvent(Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
    prompt,
    userChoice: new Promise(() => {}),
  }));
}

test.each(["Not now", "Close"])("%s dismisses across remounts without prompting", button => {
  setLanguage("en");
  const { unmount } = render(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  const prompt = vi.fn();
  offerAndroidInstall(prompt);
  fireEvent.click(screen.getByRole("button", { name: button }));
  expect(prompt).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).toBeNull();
  unmount();
  render(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("iOS Home Screen launch hides the dialog", () => {
  vi.stubGlobal("navigator", { standalone: true });
  render(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("an open employee announcement takes priority and the install invite resumes after it closes", async () => {
  setLanguage("en");
  const { rerender } = render(<BrowserRouter>
    <div role="dialog" aria-modal="true" aria-label="Employee announcement" />
    <EmployeePwaInstallDialog />
  </BrowserRouter>);
  expect(screen.getByRole("dialog", { name: "Employee announcement" })).toBeVisible();
  expect(screen.queryByRole("dialog", { name: "Add GF to your home screen" })).toBeNull();
  rerender(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  await waitFor(() => expect(screen.getByRole("dialog", { name: "Add GF to your home screen" })).toBeVisible());
});

test.each(["accepted", "dismissed", "rejected", "pending"])("Android calls prompt before navigating (%s)", async outcome => {
  vi.useFakeTimers();
  setLanguage("en");
  window.history.replaceState(null, "", "/swap");
  const prompt = vi.fn(() => {
    expect(window.location.pathname).toBe("/swap");
    if (outcome === "rejected") return Promise.reject(new Error("Prompt rejected"));
    if (outcome === "pending") return new Promise(() => {});
    return Promise.resolve({ outcome });
  });
  offerAndroidInstall(prompt);

  render(<StrictMode><BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter></StrictMode>);
  const button = screen.getByRole("button", { name: "Install" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(prompt).toHaveBeenCalledTimes(1);
  expect(window.location.pathname).toBe("/swap");

  await act(async () => {
    // Let settled browser promises navigate without relying on the timeout.
    if (outcome === "pending") await vi.runAllTimersAsync();
  });
  expect(window.location.pathname + window.location.search).toBe("/install?topic=getting-started");
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("appinstalled hides the invite for the remainder of the document", () => {
  setLanguage("en");
  offerAndroidInstall(vi.fn());
  const { unmount } = render(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  expect(screen.getByRole("dialog", { name: "Add GF to your home screen" })).toBeVisible();
  act(() => { window.dispatchEvent(new Event("appinstalled")); });
  expect(screen.queryByRole("dialog")).toBeNull();
  unmount();
  render(<BrowserRouter><EmployeePwaInstallDialog /></BrowserRouter>);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sessionStorage.getItem("gf3.pwa.install.dismissed")).toBeNull();
});
