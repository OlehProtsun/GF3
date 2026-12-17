import { getPwaLaunchMode } from "./pwaDisplayMode";

type InstallChoice = { outcome: "accepted" | "dismissed"; platform: string };

interface BeforeInstallPromptEvent extends Event {
  prompt(): Promise<InstallChoice | void> | void;
  readonly userChoice: Promise<InstallChoice>;
}

const promptTimeoutMs = 5_000;
const usedEvents = new WeakSet<BeforeInstallPromptEvent>();
const installedListeners = new Set<() => void>();
let initialized = false;
let installed = false;
let deferredPrompt: BeforeInstallPromptEvent | undefined;
let prompting = false;

export function isAndroidDevice() {
  return typeof navigator !== "undefined" && /\bAndroid\b/i.test(navigator.userAgent);
}

export function initializePwaInstall() {
  if (initialized || typeof window === "undefined") return;
  initialized = true;

  window.addEventListener("beforeinstallprompt", event => {
    if (!isAndroidDevice() || getPwaLaunchMode() !== "browser" || installed) return;
    const candidate = event as BeforeInstallPromptEvent;
    if (typeof candidate.prompt !== "function" || usedEvents.has(candidate)) return;
    candidate.preventDefault();
    deferredPrompt = candidate;
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt = undefined;
    installed = true;
    installedListeners.forEach(listener => listener());
  });
}

export function wasPwaInstalled() {
  return installed;
}

export function subscribePwaInstalled(listener: () => void) {
  installedListeners.add(listener);
  return () => { installedListeners.delete(listener); };
}

export function promptAndroidPwaInstall(): Promise<InstallChoice["outcome"] | undefined> | undefined {
  const event = deferredPrompt;
  if (!event || prompting || installed || !isAndroidDevice() || getPwaLaunchMode() !== "browser") return;

  deferredPrompt = undefined;
  usedEvents.add(event);
  prompting = true;

  const prompt = new Promise<InstallChoice>((resolve, reject) => {
    // Observe both promises, including when prompt() throws synchronously.
    event.userChoice.then(resolve, reject);
    Promise.resolve(event.prompt()).then(choice => {
      if (choice) resolve(choice);
    }, reject);
  });
  let timeout: ReturnType<typeof setTimeout>;
  const fallback = new Promise<undefined>(resolve => {
    timeout = setTimeout(resolve, promptTimeoutMs);
  });
  return Promise.race([prompt, fallback])
    .then(choice => choice?.outcome, () => undefined)
    .finally(() => {
      clearTimeout(timeout);
      prompting = false;
    });
}
