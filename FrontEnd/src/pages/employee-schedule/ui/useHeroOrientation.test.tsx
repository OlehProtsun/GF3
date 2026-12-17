import { StrictMode } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getLanguage, setLanguage } from "@shared/i18n";
import { EmployeeScheduleHero } from "./EmployeeScheduleHero";

function mountHero() {
  const view = render(
    <StrictMode>
      <EmployeeScheduleHero schedules={[]} employeeId={1} displayName="Alex" isLoading={false} hasError={false} />
    </StrictMode>,
  );
  const hero = screen.getByRole("region", { name: "Your upcoming shifts" });
  return { ...view, hero };
}

function emitOrientation(beta?: number | null, gamma?: number | null) {
  window.dispatchEvent(Object.assign(new Event("deviceorientation"), { beta, gamma }));
}

function tilt(hero: HTMLElement) {
  return ["--hero-tilt-x", "--hero-tilt-y"].map(property => Number(hero.style.getPropertyValue(property)));
}

const frames = new Map<number, FrameRequestCallback>();
let time: number;
let frameId: number;
let media: EventTarget & { matches: boolean };
let orientation: EventTarget & { angle: number };
const isDocumentHidden = vi.fn(() => false);

function advanceFrame() {
  time += 16;
  const pending = [...frames.values()];
  frames.clear();
  pending.forEach(callback => callback(time));
}

function settle() {
  for (let frame = 0; frame < 60 && frames.size > 0; frame++) advanceFrame();
  expect(frames.size).toBe(0);
}

let originalLanguage: ReturnType<typeof getLanguage>;

beforeEach(() => {
  originalLanguage = getLanguage();
  setLanguage("en");
  frames.clear();
  time = frameId = 0;
  media = Object.assign(new EventTarget(), { matches: false });
  orientation = Object.assign(new EventTarget(), { angle: 0 });
  vi.stubGlobal("matchMedia", () => media);
  vi.stubGlobal("DeviceOrientationEvent", Event);
  vi.stubGlobal("IntersectionObserver", undefined);
  vi.stubGlobal("screen", { orientation });
  isDocumentHidden.mockReturnValue(false);
  vi.spyOn(document, "hidden", "get").mockImplementation(isDocumentHidden);
  vi.spyOn(performance, "now").mockImplementation(() => time);
  vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
    frames.set(++frameId, callback);
    return frameId;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(id => { frames.delete(id); });
});

afterEach(() => {
  cleanup();
  setLanguage(originalLanguage);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Employee Schedule Hero orientation", () => {
  it("renders a static Hero when orientation is unsupported", () => {
    vi.stubGlobal("DeviceOrientationEvent", undefined);
    const { hero } = mountHero();
    expect(screen.getByRole("heading", { name: "Hey, Alex" })).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
    emitOrientation(15, 20);
    emitOrientation(0, 0);
    expect(tilt(hero)).toEqual([0, 0]);
    expect(frames.size).toBe(0);
  });

  it("calibrates without moving, ignores invalid data and smooths both axes to bounded targets", () => {
    const { hero } = mountHero();
    emitOrientation(null, 100);
    emitOrientation(140);
    emitOrientation(NaN, 20);
    emitOrientation(75, Infinity);
    emitOrientation(170, 20);
    emitOrientation(170.5, 19.5);
    expect(frames.size).toBe(0);

    emitOrientation(170, 38);
    advanceFrame();
    expect(tilt(hero)[0]).toBeGreaterThan(0);
    expect(tilt(hero)[0]).toBeLessThan(0.50);
    expect(tilt(hero)[1]).toBe(0);
    settle();
    expect(tilt(hero)).toEqual([0.50, 0]);

    emitOrientation(-172, 20);
    settle();
    expect(tilt(hero)).toEqual([0, 0.50]);
    emitOrientation(110, 75);
    emitOrientation(110, 75);
    expect(frames.size).toBe(1);
    settle();
    expect(tilt(hero)).toEqual([1, -1]);
    emitOrientation(110, 75);
    emitOrientation(0, -Infinity);
    expect(frames.size).toBe(0);
  });

  it("recalibrates and keeps axes relative to the screen after rotation", () => {
    const { hero } = mountHero();
    emitOrientation(20, 10);
    emitOrientation(20, 50);
    settle();
    expect(tilt(hero)).toEqual([1, 0]);
    orientation.angle = 90;
    orientation.dispatchEvent(new Event("change"));
    emitOrientation(70, 60);
    settle();
    expect(tilt(hero)).toEqual([0, 0]);
    emitOrientation(105, 25);
    settle();
    expect(tilt(hero)).toEqual([-1, -1]);
  });

  it.each(["granted", "denied", "rejected"] as const)("handles a permission request that is %s", async outcome => {
    let resolvePermission!: (permission: PermissionState) => void;
    let rejectPermission!: (error: Error) => void;
    const pendingPermission = new Promise<PermissionState>((resolve, reject) => {
      resolvePermission = resolve;
      rejectPermission = reject;
    });
    const request = vi.fn(() => pendingPermission);
    vi.stubGlobal("DeviceOrientationEvent", class extends Event { static requestPermission = request; });
    const { hero, unmount } = mountHero();
    emitOrientation(0, 0);
    emitOrientation(45, 45);
    expect(frames.size).toBe(0);
    expect(request).not.toHaveBeenCalled();
    const button = screen.getByRole("button", { name: "Enable tilt reflections" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(request).toHaveBeenCalledTimes(1);
    // Flush the passive effect that attaches the sensor, not just the DOM
    // update that removes the permission button after the request settles.
    await act(async () => {
      if (outcome === "rejected") rejectPermission(new Error("Permission unavailable"));
      else resolvePermission(outcome);
    });
    expect(button).not.toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(1);

    emitOrientation(0, 0);
    emitOrientation(45, 45);
    const expected = outcome === "granted" ? 1 : 0;
    expect(frames.size).toBe(expected);
    settle();
    expect(tilt(hero)).toEqual([expected, expected]);
    if (outcome !== "granted") {
      unmount();
      mountHero();
      expect(screen.queryByRole("button")).toBeNull();
    }
  });

  it("does not offer motion permission with reduced motion enabled", () => {
    const request = vi.fn();
    vi.stubGlobal("DeviceOrientationEvent", class extends Event { static requestPermission = request; });
    media.matches = true;
    mountHero();
    expect(screen.queryByRole("button")).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it("cancels work on preference changes and in the background, and resumes from a new reference", () => {
    const { hero } = mountHero();
    emitOrientation(0, 0);
    emitOrientation(45, 45);
    advanceFrame();

    act(() => {
      media.matches = true;
      media.dispatchEvent(new Event("change"));
    });
    expect(tilt(hero)).toEqual([0, 0]);
    emitOrientation(0, 0);
    emitOrientation(40, 40);
    expect(frames.size).toBe(0);

    act(() => {
      media.matches = false;
      media.dispatchEvent(new Event("change"));
    });
    emitOrientation(10, 10);
    emitOrientation(30, 30);
    expect(frames.size).toBe(1);
    isDocumentHidden.mockReturnValue(true);
    document.dispatchEvent(new Event("visibilitychange"));
    emitOrientation(30, 30);
    emitOrientation(0, 0);
    expect(frames.size).toBe(0);
    expect(tilt(hero)).toEqual([0, 0]);

    isDocumentHidden.mockReturnValue(false);
    document.dispatchEvent(new Event("visibilitychange"));
    emitOrientation(55, 55);
    expect(frames.size).toBe(0);
    emitOrientation(10, 10);
    settle();
    expect(tilt(hero)).toEqual([-1, -1]);
  });

  it("listens only while the Hero intersects and removes every listener on repeated mounts", () => {
    let reportVisibility: (isIntersecting: boolean) => void = () => {};
    const disconnect = vi.fn();
    vi.stubGlobal("IntersectionObserver", class {
      constructor(callback: IntersectionObserverCallback) {
        reportVisibility = isIntersecting => callback([{ isIntersecting } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
      }
      observe() {}
      disconnect = disconnect;
      takeRecords() { return []; }
    });
    const add = vi.spyOn(window, "addEventListener");
    const remove = vi.spyOn(window, "removeEventListener");

    for (let mount = 0; mount < 2; mount++) {
      const { hero, unmount } = mountHero();
      emitOrientation(0, 0);
      emitOrientation(45, 45);
      expect(frames.size).toBe(0);
      reportVisibility(true);
      emitOrientation(0, 0);
      emitOrientation(40, 40);
      advanceFrame();
      expect(tilt(hero)[0]).toBeGreaterThan(0);
      reportVisibility(false);
      expect(tilt(hero)).toEqual([0, 0]);
      expect(frames.size).toBe(0);

      reportVisibility(true);
      emitOrientation(30, 30);
      emitOrientation(30, 45);
      expect(frames.size).toBe(1);
      unmount();
      expect(frames.size).toBe(0);
    }

    expect(disconnect).toHaveBeenCalledTimes(4);
    const added = add.mock.calls.filter(([event]) => event === "deviceorientation").map(([, callback]) => callback);
    const removed = remove.mock.calls.filter(([event]) => event === "deviceorientation").map(([, callback]) => callback);
    expect(added).toHaveLength(4);
    expect(removed).toEqual(added);
  });
});


describe("Hero static fallback regressions", () => {
  it("keeps its neutral layout and schedules no animation after permission is granted but no samples arrive", async () => {
    const request = vi.fn(async () => "granted");
    vi.stubGlobal("DeviceOrientationEvent", class extends Event { static requestPermission = request; });
    const { hero } = mountHero();
    const button = screen.getByRole("button", { name: "Enable tilt reflections" });
    expect(request).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(button); });
    expect(request).toHaveBeenCalledOnce();
    advanceFrame();
    advanceFrame();
    expect(frames.size).toBe(0);
    expect(hero.getAttribute("style")).toBeNull();
    expect(screen.getByRole("heading", { name: "Hey, Alex" })).toBeVisible();
    expect(screen.getAllByText("Day off")).toHaveLength(2);
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("ignores an exposed API in an insecure context without asking for permission", () => {
    const request = vi.fn(async () => "granted");
    vi.stubGlobal("DeviceOrientationEvent", class extends Event { static requestPermission = request; });
    vi.stubGlobal("isSecureContext", false);
    const { hero } = mountHero();
    emitOrientation(0, 0);
    emitOrientation(40, 50);
    expect(request).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Enable tilt reflections" })).toBeNull();
    expect(frames.size).toBe(0);
    expect(hero.style.getPropertyValue("--hero-tilt-x")).toBe("");
    expect(hero.style.getPropertyValue("--hero-tilt-y")).toBe("");
  });

  it("does not accumulate drift under repeated sub-threshold orientation noise", () => {
    const { hero } = mountHero();
    emitOrientation(35, -25);
    for (let i = 0; i < 80; i++) {
      const noise = i % 2 ? 0.9 : -0.9;
      emitOrientation(35 + noise, -25 - noise);
      advanceFrame();
    }
    expect(tilt(hero)).toEqual([0, 0]);
    expect(frames.size).toBe(0);
  });

  it("keeps finite interpolated styles and does not lose the calibrated pose when invalid data interrupts a tilt", () => {
    const { hero } = mountHero();
    emitOrientation(20, 10);
    emitOrientation(55, -25);
    advanceFrame();
    const moving = tilt(hero);
    expect(moving[0]).toBeLessThan(0);
    expect(moving[1]).toBeGreaterThan(0);
    for (const [beta, gamma] of [[null, 100], [NaN, 0], [25, Infinity], [25, undefined]]) {
      emitOrientation(beta, gamma);
      advanceFrame();
      expect(tilt(hero).every(axis => Number.isFinite(axis) && Math.abs(axis) <= 1)).toBe(true);
    }
    settle();
    expect(tilt(hero)).toEqual([-1, 1]);
    emitOrientation(20, 10);
    settle();
    expect(tilt(hero)).toEqual([0, 0]);
  });

  it("ignores a grant received in the background and waits for fresh calibration after return", async () => {
    let finish!: (value: string) => void;
    const request = vi.fn(() => new Promise<string>(resolve => { finish = resolve; }));
    vi.stubGlobal("DeviceOrientationEvent", class extends Event { static requestPermission = request; });
    const { hero } = mountHero();
    fireEvent.click(screen.getByRole("button", { name: "Enable tilt reflections" }));
    isDocumentHidden.mockReturnValue(true);
    document.dispatchEvent(new Event("visibilitychange"));
    await act(async () => { finish("granted"); });
    emitOrientation(60, 60);
    emitOrientation(-60, -60);
    expect(frames.size).toBe(0);
    expect(tilt(hero)).toEqual([0, 0]);
    isDocumentHidden.mockReturnValue(false);
    document.dispatchEvent(new Event("visibilitychange"));
    emitOrientation(20, 10);
    expect(frames.size).toBe(0);
    emitOrientation(20, 45);
    settle();
    expect(tilt(hero)).toEqual([1, 0]);
  });
});

describe("Hero orientation diagnostics", () => {
  const priorLocation = window.location.href;
  const priorClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  const writeText = vi.fn(async (_value: string) => {});

  beforeEach(() => {
    window.history.replaceState(null, "", "/schedule?heroDebug=1");
    writeText.mockClear();
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    // jsdom does not implement pseudo-elements. Browser rendering is checked separately.
    const read = window.getComputedStyle.bind(window);
    vi.spyOn(window, "getComputedStyle").mockImplementation((element, pseudo) =>
      pseudo ? Object.assign(document.createElement("div").style, { transform: "matrix(1, 0, 0, 1, 12, 4)" }) : read(element));
  });

  afterEach(() => {
    window.history.replaceState(null, "", priorLocation);
    if (priorClipboard) Object.defineProperty(navigator, "clipboard", priorClipboard);
    else Reflect.deleteProperty(navigator, "clipboard");
  });

  const panel = () => screen.findByRole("complementary", { name: "Hero orientation diagnostics" });
  const button = (name: string) => screen.getByRole("button", { name });
  async function copy() {
    await act(async () => { fireEvent.click(button("Copy diagnostics")); });
    const text = writeText.mock.calls.at(-1)?.[0];
    expect(text).toBeTruthy();
    return JSON.parse(text!);
  }

  it("isolates manual previews from raw events and resumes live calibration through production smoothing", async () => {
    const { hero } = mountHero();
    await panel();
    for (const [label, expected] of [
      ["Left", [-1, 0]], ["Right", [1, 0]], ["Forward", [0, -1]], ["Backward", [0, 1]], ["Neutral", [0, 0]],
    ] as const) {
      fireEvent.click(button(label));
      settle();
      expect(tilt(hero)).toEqual(expected);
    }
    fireEvent.click(button("Right"));
    settle();
    const manual = await copy();
    expect(manual.raw.events).toBe(0);
    expect(manual.raw.beta).toBeNull();
    expect(manual.production.processed).toBe(0);
    expect(manual.production.current).toEqual({ x: 1, y: 0 });
    expect(manual.rendering["--hero-tilt-x"]).toBe("1.0000");
    expect(manual.rendering.reflection.transform).toBe("matrix(1, 0, 0, 1, 12, 4)");
    emitOrientation(0, 25);
    expect((await copy()).production.lastRejection).toBe("Manual preview");
    fireEvent.click(button("Live sensors"));
    settle();
    emitOrientation(null, 10);
    emitOrientation(5, 0);
    emitOrientation(5, -35);
    settle();
    expect(tilt(hero)).toEqual([-1, 0]);
    const live = await copy();
    expect(live.raw).toMatchObject({ events: 4, valid: 3, invalid: 1, scripted: 4, gamma: -35 });
    expect(live.production).toMatchObject({
      listenerAttached: true, processed: 2, rejected: 2, baseline: { beta: 5, gamma: 0 },
      target: { x: -1, y: 0 }, manual: null, rafActive: false,
    });
    fireEvent.click(button("Reset calibration"));
    settle();
    expect(tilt(hero)).toEqual([0, 0]);
    expect((await copy()).production.baseline).toBeNull();
    fireEvent.click(button("Reset counters"));
    const reset = await copy();
    expect(reset.raw.events).toBe(0);
    expect(reset.production).toMatchObject({ processed: 0, rejected: 0, lastRejection: null });
    expect(screen.getByRole("status")).toHaveTextContent("Copied");
  });

  it("requests permission only on a user click, reports an error, and supports a deliberate retry", async () => {
    const request = vi.fn().mockRejectedValueOnce(new Error("Motion blocked")).mockResolvedValueOnce("denied").mockResolvedValueOnce("granted");
    vi.stubGlobal("DeviceOrientationEvent", class extends Event { static requestPermission = request; });
    const { hero, unmount } = mountHero();
    await panel();
    expect(request).not.toHaveBeenCalled();
    expect((await copy()).environment.permission).toBe("required");
    fireEvent.click(button("Left"));
    settle();
    expect(tilt(hero)).toEqual([-1, 0]);
    fireEvent.click(button("Enable motion sensors"));
    expect(request).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByText("Motion blocked")).toBeInTheDocument());
    expect((await copy()).environment).toMatchObject({ permission: "error", permissionError: "Motion blocked" });
    await act(async () => { fireEvent.click(button("Enable motion sensors")); });
    expect((await copy()).environment.permission).toBe("denied");
    await act(async () => { fireEvent.click(button("Enable motion sensors")); });
    const granted = await copy();
    expect(granted.environment).toMatchObject({ permission: "granted", permissionError: null });
    expect(granted.production.listenerAttached).toBe(true);
    expect(button("Enable motion sensors")).toBeDisabled();
    unmount();
    window.history.replaceState(null, "", "/schedule");
    mountHero();
    expect(screen.queryByRole("complementary")).toBeNull();
    expect(button("Enable tilt reflections")).toBeEnabled();
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("explains Reduced Motion without attaching sensors or enabling previews", async () => {
    media.matches = true;
    const add = vi.spyOn(window, "addEventListener");
    const { hero } = mountHero();
    await panel();
    expect(button("Left")).toBeDisabled();
    expect(button("Enable motion sensors")).toBeDisabled();
    fireEvent.click(button("Left"));
    expect(tilt(hero)).toEqual([0, 0]);
    const data = await copy();
    expect(data.production.disabledReason).toBe("Reduced Motion");
    expect(data.environment.reducedMotion).toBe(true);
    expect(add.mock.calls.some(([event]) => event === "deviceorientation")).toBe(false);
  });

  it("cleans up the diagnostic listener on leaving the exact query and keeps normal tracking", async () => {
    const listeners = new Set<EventListenerOrEventListenerObject>();
    const add = window.addEventListener.bind(window);
    const remove = window.removeEventListener.bind(window);
    vi.spyOn(window, "addEventListener").mockImplementation((name, listener, options) => {
      if (name === "deviceorientation") listeners.add(listener);
      add(name, listener, options);
    });
    vi.spyOn(window, "removeEventListener").mockImplementation((name, listener, options) => {
      if (name === "deviceorientation") listeners.delete(listener);
      remove(name, listener, options);
    });
    const view = mountHero();
    await panel();
    expect(listeners.size).toBe(2);
    window.history.replaceState(null, "", "/schedule?heroDebug=10");
    view.rerender(<StrictMode><EmployeeScheduleHero schedules={[]} employeeId={1} displayName="Alex" isLoading={false} hasError={false} /></StrictMode>);
    expect(screen.queryByRole("complementary")).toBeNull();
    expect(listeners.size).toBe(1);
    emitOrientation(0, 0);
    emitOrientation(35, 0);
    settle();
    expect(tilt(view.hero)).toEqual([0, 1]);
    view.unmount();
    expect(listeners.size).toBe(0);
  });
});
