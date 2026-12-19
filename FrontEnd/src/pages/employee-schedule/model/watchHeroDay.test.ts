import { afterEach, describe, expect, it, vi } from "vitest";
import { watchHeroDay } from "./watchHeroDay";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("account theme calendar", () => {
  it("refreshes at the server's midnight even across a 23-hour Warsaw day and stops after unmount", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-03-28T23:00:00Z"));
    const refresh = vi.fn();
    const stop = watchHeroDay("2026-03-29T22:00:00Z", refresh);
    vi.advanceTimersByTime(23 * 3_600_000 - 1);
    expect(refresh).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(refresh).toHaveBeenCalledOnce();
    window.dispatchEvent(new Event("focus"));
    expect(refresh).toHaveBeenCalledOnce();
    stop();
    vi.advanceTimersByTime(60_000);
    window.dispatchEvent(new Event("online"));
    expect(refresh).toHaveBeenCalledOnce();
  });

  it("does not fetch for a hidden tab and catches up on returning to the app", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-10-24T21:59:59Z"));
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const refresh = vi.fn();
    const stop = watchHeroDay("2026-10-24T22:00:00Z", refresh);
    vi.advanceTimersByTime(5_000);
    expect(refresh).not.toHaveBeenCalled();
    state.mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(refresh).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(60_000);
    expect(refresh).toHaveBeenCalledTimes(2);
    stop();
  });
});
