import { afterEach, beforeEach, expect, it, vi } from "vitest";

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllGlobals());

it("sets the exact count, skips identical updates and clears at zero", async () => {
  const setAppBadge = vi.fn().mockResolvedValue(undefined);
  const clearAppBadge = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { setAppBadge, clearAppBadge });
  const { updatePwaAppBadge } = await import("./pwaAppBadge");

  updatePwaAppBadge(1);
  await Promise.resolve();
  updatePwaAppBadge(1);
  updatePwaAppBadge(120);
  await Promise.resolve();
  updatePwaAppBadge(0);

  expect(setAppBadge.mock.calls).toEqual([[1], [120]]);
  expect(clearAppBadge).toHaveBeenCalledOnce();
});

it("supports browsers without the API and uses zero when only setAppBadge is available", async () => {
  vi.stubGlobal("navigator", {});
  const { updatePwaAppBadge } = await import("./pwaAppBadge");
  expect(() => updatePwaAppBadge(1)).not.toThrow();
  expect(() => updatePwaAppBadge(0)).not.toThrow();

  const setAppBadge = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { setAppBadge });
  updatePwaAppBadge(0);
  expect(setAppBadge).toHaveBeenCalledWith(0);
});

it("allows retry after a rejected update", async () => {
  const setAppBadge = vi.fn().mockRejectedValueOnce(new Error("Badge unavailable")).mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { setAppBadge });
  const { updatePwaAppBadge } = await import("./pwaAppBadge");

  updatePwaAppBadge(1);
  await Promise.resolve();
  updatePwaAppBadge(1);
  expect(setAppBadge.mock.calls).toEqual([[1], [1]]);
});

it("drops queued counts from an old session and clears after its in-flight call", async () => {
  let finish!: () => void;
  const setAppBadge = vi.fn().mockReturnValueOnce(new Promise<void>(resolve => { finish = resolve; }));
  const clearAppBadge = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { setAppBadge, clearAppBadge });
  const { updatePwaAppBadge } = await import("./pwaAppBadge");

  updatePwaAppBadge(1);
  updatePwaAppBadge(2);
  updatePwaAppBadge(3);
  updatePwaAppBadge(0);
  expect(clearAppBadge).not.toHaveBeenCalled();
  finish();
  await Promise.resolve();

  expect(setAppBadge.mock.calls).toEqual([[1]]);
  expect(clearAppBadge).toHaveBeenCalledOnce();
});
