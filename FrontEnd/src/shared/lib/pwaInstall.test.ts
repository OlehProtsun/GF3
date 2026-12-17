import { afterEach, beforeEach, expect, test, vi } from "vitest";

let pwaInstall: typeof import("./pwaInstall");
let browser: EventTarget;

function offerInstall() {
  const event = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
    prompt: vi.fn<() => Promise<void | { outcome: "accepted" | "dismissed"; platform: string }>>(),
    userChoice: new Promise<{ outcome: "accepted" | "dismissed"; platform: string }>(() => {}),
  });
  event.prompt.mockReturnValue(new Promise(() => {}));
  browser.dispatchEvent(event);
  return event;
}

beforeEach(async () => {
  vi.resetModules();
  browser = new EventTarget();
  vi.stubGlobal("window", browser);
  vi.stubGlobal("navigator", { userAgent: "Mozilla/5.0 (Linux; Android 15)" });
  pwaInstall = await import("./pwaInstall");
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test.each(["accepted", "dismissed"] as const)("retains the early offer and consumes it before %s", async outcome => {
  pwaInstall.initializePwaInstall();
  const event = offerInstall();
  event.prompt.mockResolvedValue({ outcome, platform: "web" });
  expect(event.defaultPrevented).toBe(true);
  const choice = pwaInstall.promptAndroidPwaInstall();
  expect(event.prompt).toHaveBeenCalledTimes(1);
  expect(pwaInstall.promptAndroidPwaInstall()).toBeUndefined();
  await expect(choice).resolves.toBe(outcome);
  browser.dispatchEvent(event);
  expect(pwaInstall.promptAndroidPwaInstall()).toBeUndefined();
  expect(pwaInstall.wasPwaInstalled()).toBe(false);
});

test("supports a decision delivered through userChoice", async () => {
  pwaInstall.initializePwaInstall();
  const event = offerInstall();
  event.userChoice = Promise.resolve({ outcome: "dismissed", platform: "" });
  event.prompt.mockResolvedValue(undefined);
  await expect(pwaInstall.promptAndroidPwaInstall()).resolves.toBe("dismissed");
});

test.each(["prompt rejection", "choice rejection", "synchronous throw"])("handles %s without propagating it", async failure => {
  pwaInstall.initializePwaInstall();
  const event = offerInstall();
  const error = new Error(failure);
  if (failure === "prompt rejection") event.prompt.mockRejectedValue(error);
  if (failure === "choice rejection") event.userChoice = Promise.reject(error);
  if (failure === "synchronous throw") event.prompt.mockImplementation(() => { throw error; });

  await expect(pwaInstall.promptAndroidPwaInstall()).resolves.toBeUndefined();
  expect(pwaInstall.promptAndroidPwaInstall()).toBeUndefined();
});

test("stops waiting when neither browser promise settles", async () => {
  vi.useFakeTimers();
  pwaInstall.initializePwaInstall();
  const event = offerInstall();
  const choice = pwaInstall.promptAndroidPwaInstall();
  // A second offer must not allow a second prompt while the first one is pending.
  offerInstall();
  expect(pwaInstall.promptAndroidPwaInstall()).toBeUndefined();
  await vi.runAllTimersAsync();
  await expect(choice).resolves.toBeUndefined();
  expect(event.prompt).toHaveBeenCalledTimes(1);
});

test("registers once and clears the offer on appinstalled", () => {
  const addEventListener = vi.spyOn(browser, "addEventListener");
  pwaInstall.initializePwaInstall();
  pwaInstall.initializePwaInstall();
  expect(addEventListener.mock.calls.map(([name]) => name)).toEqual(["beforeinstallprompt", "appinstalled"]);

  const event = offerInstall();
  const notify = vi.fn();
  const unsubscribe = pwaInstall.subscribePwaInstalled(notify);
  browser.dispatchEvent(new Event("appinstalled"));
  expect(notify).toHaveBeenCalledTimes(1);
  expect(pwaInstall.wasPwaInstalled()).toBe(true);
  expect(pwaInstall.promptAndroidPwaInstall()).toBeUndefined();
  expect(event.prompt).not.toHaveBeenCalled();
  expect(offerInstall().defaultPrevented).toBe(false);
  unsubscribe();
});

test.each([
  { userAgent: "Mozilla/5.0 (iPhone)", standalone: false },
  { userAgent: "Mozilla/5.0 (Windows NT 10.0)", standalone: false },
  { userAgent: "Mozilla/5.0 (Linux; Android 15)", standalone: true },
])("leaves other installation flows alone (%o)", navigator => {
  vi.stubGlobal("navigator", navigator);
  Object.assign(browser, { navigator });
  pwaInstall.initializePwaInstall();
  expect(offerInstall().defaultPrevented).toBe(false);
  expect(pwaInstall.promptAndroidPwaInstall()).toBeUndefined();
});
