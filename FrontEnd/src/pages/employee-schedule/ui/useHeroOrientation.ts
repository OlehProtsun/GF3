import { useEffect, useRef, useState, type RefObject } from "react";

type OrientationApi = typeof DeviceOrientationEvent & {
  requestPermission?: () => Promise<PermissionState>;
};

const reducedMotionQuery = "(prefers-reduced-motion: reduce)";
const tiltLimit = 35;
const deadZone = 1;
const convergence = 0.004;
const declinedOrientationApis = new WeakSet<OrientationApi>();
const smoothingTime = 52;

function angleDifference(angle: number, neutral: number) {
  return (((angle - neutral + 180) % 360 + 360) % 360) - 180;
}

function normalizeTilt(angle: number) {
  return Math.sign(angle) * Math.min(1, Math.max(0, Math.abs(angle) - deadZone) / (tiltLimit - deadZone));
}

type XY = { x: number; y: number };
type DebugControls = {
  preview: (direction: XY | null) => void;
  resetCalibration: () => void;
  read: () => {
    listening: boolean;
    visible: boolean;
    manual: XY | null;
    baseline: { beta: number; gamma: number } | null;
    normalized: XY | null;
    target: XY;
    current: XY;
    rafActive: boolean;
  };
};

export type HeroOrientationDiagnostics = {
  processed: number;
  rejected: number;
  lastRejection: string | null;
  permissionError: string | null;
  controls: DebugControls | null;
};

export function useHeroOrientation(heroRef: RefObject<HTMLElement | null>, debugEnabled = false) {
  const api = window.DeviceOrientationEvent as OrientationApi | undefined;
  const supported = typeof api === "function" && window.isSecureContext !== false;
  const needsPermission = supported && typeof api.requestPermission === "function";
  const [permission, setPermission] = useState<PermissionState>("prompt");
  const requestStarted = useRef(false);
  const diagnostics = useRef<HeroOrientationDiagnostics | null>(null);
  useEffect(() => {
    if (!debugEnabled) return;
    diagnostics.current = { processed: 0, rejected: 0, lastRejection: null, permissionError: null, controls: null };
    return () => { diagnostics.current = null; };
  }, [debugEnabled]);
  const [motionPreference] = useState(() => window.matchMedia?.(reducedMotionQuery));
  const [reducedMotion, setReducedMotion] = useState(() => motionPreference?.matches ?? false);

  useEffect(() => {
    const sync = () => setReducedMotion(motionPreference?.matches ?? false);
    if (motionPreference && !motionPreference.addEventListener) {
      motionPreference.addListener(sync);
      return () => motionPreference.removeListener(sync);
    }
    motionPreference?.addEventListener("change", sync);
    return () => motionPreference?.removeEventListener("change", sync);
  }, [motionPreference]);

  useEffect(() => {
    const hero = heroRef.current;
    const debug = debugEnabled ? diagnostics.current : null;
    const canListen = supported && (!needsPermission || permission === "granted");
    // A manual preview can diagnose rendering without sensor access, never with Reduced Motion.
    if (!hero || reducedMotion || (!canListen && !debug)) return;

    const { style } = hero;
    const screenOrientation = window.screen.orientation;
    const getScreenAngle = () => screenOrientation?.angle ?? window.orientation ?? 0;
    const orientationTarget = screenOrientation ?? window;
    const orientationEvent = screenOrientation ? "change" : "orientationchange";
    let screenAngle = getScreenAngle();
    let neutral: { beta: number; gamma: number } | undefined;
    let visible = typeof IntersectionObserver === "undefined";
    let listening = false;
    let frame: number | undefined;
    let previousTime = 0;
    let currentX = 0;
    let currentY = 0;
    let targetX = 0;
    let targetY = 0;
    let manual: XY | null = null;
    let normalized: XY | null = null;

    function interpolate(time: number) {
      const weight = 1 - Math.exp(-(time - previousTime) / smoothingTime);
      previousTime = time;
      currentX += (targetX - currentX) * weight;
      currentY += (targetY - currentY) * weight;
      const settled = Math.abs(targetX - currentX) < convergence && Math.abs(targetY - currentY) < convergence;
      if (settled) {
        currentX = targetX;
        currentY = targetY;
      }
      style.setProperty("--hero-tilt-x", currentX.toFixed(4));
      style.setProperty("--hero-tilt-y", currentY.toFixed(4));
      frame = settled ? undefined : window.requestAnimationFrame(interpolate);
    }

    function moveTo(x: number, y: number) {
      if (x === targetX && y === targetY) return;
      targetX = x;
      targetY = y;
      if (frame === undefined) {
        previousTime = performance.now();
        frame = window.requestAnimationFrame(interpolate);
      }
    }

    function resetCalibration() {
      screenAngle = getScreenAngle();
      neutral = undefined;
      normalized = null;
      manual = null;
      moveTo(0, 0);
    }

    function onOrientation({ beta, gamma }: DeviceOrientationEvent) {
      if (manual || typeof beta !== "number" || typeof gamma !== "number" || !Number.isFinite(beta) || !Number.isFinite(gamma)) {
        if (debug) {
          debug.rejected++;
          debug.lastRejection = manual ? "Manual preview" : "Missing or non-finite beta/gamma";
        }
        return;
      }
      if (debug) debug.processed++;
      if (screenAngle !== getScreenAngle()) resetCalibration();
      if (!neutral) {
        neutral = { beta, gamma };
        return;
      }

      const horizontal = angleDifference(gamma, neutral.gamma);
      const vertical = angleDifference(beta, neutral.beta);
      const rotation = screenAngle * Math.PI / 180;
      const cos = Math.cos(rotation);
      const sin = Math.sin(rotation);
      // Express device-axis movement in the current screen axes.
      const x = normalizeTilt(horizontal * cos - vertical * sin);
      const y = normalizeTilt(horizontal * sin + vertical * cos);
      if (debug) normalized = { x, y };
      // Quantize the target to ignore small fluctuations without rounding interpolation.
      moveTo(Math.round(x * 100) / 100, Math.round(y * 100) / 100);
    }

    function stopTracking() {
      if (listening) {
        window.removeEventListener("deviceorientation", onOrientation);
        orientationTarget.removeEventListener(orientationEvent, resetCalibration);
        listening = false;
      }
      if (frame !== undefined) window.cancelAnimationFrame(frame);
      frame = undefined;
      neutral = undefined;
      currentX = currentY = targetX = targetY = 0;
      normalized = manual = null;
      style.removeProperty("--hero-tilt-x");
      style.removeProperty("--hero-tilt-y");
    }

    function syncTracking() {
      if (document.hidden || !visible) {
        stopTracking();
      } else if (canListen && !listening) {
        window.addEventListener("deviceorientation", onOrientation, { passive: true });
        orientationTarget.addEventListener(orientationEvent, resetCalibration);
        listening = true;
      }
    }

    if (debug) {
      debug.controls = {
        read: () => ({
          listening, visible, manual, baseline: neutral ?? null, normalized,
          target: { x: targetX, y: targetY }, current: { x: currentX, y: currentY },
          rafActive: frame !== undefined,
        }),
        preview(direction) {
          if (document.hidden || !visible || motionPreference?.matches) return;
          if (!direction) return resetCalibration();
          manual = direction;
          moveTo(direction.x, direction.y);
        },
        resetCalibration,
      };
    }

    const observer = visible ? undefined : new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      syncTracking();
    });
    observer?.observe(hero);
    document.addEventListener("visibilitychange", syncTracking);
    syncTracking();
    return () => {
      if (debug) debug.controls = null;
      observer?.disconnect();
      observer?.takeRecords();
      document.removeEventListener("visibilitychange", syncTracking);
      stopTracking();
    };
  }, [heroRef, needsPermission, permission, reducedMotion, supported, debugEnabled, motionPreference]);

  const canRequestPermission = needsPermission && permission === "prompt" && !reducedMotion && !declinedOrientationApis.has(api);

  const debugCanRequest = debugEnabled && needsPermission && permission !== "granted" && !reducedMotion;
  const sensorPermission = !supported ? "unsupported"
    : !needsPermission ? "unknown"
    : permission !== "prompt" ? permission
    : declinedOrientationApis.has(api) ? "denied" : "required";

  async function requestPermission() {
    if ((!canRequestPermission && !debugCanRequest) || !api?.requestPermission || requestStarted.current || motionPreference?.matches) return;
    requestStarted.current = true;
    const debug = diagnostics.current;
    if (debug) debug.permissionError = null;
    try {
      if (await api.requestPermission() === "granted") {
        // A successful explicit retry in diagnostics supersedes a prior in-session denial.
        declinedOrientationApis.delete(api);
        setPermission("granted");
        return;
      }
    } catch (error) {
      if (debug) debug.permissionError = error instanceof Error ? error.message || error.name : String(error);
      // A rejected request uses the same static fallback as a denial.
    } finally {
      requestStarted.current = false;
    }
    declinedOrientationApis.add(api);
    setPermission("denied");
  }

  function resetDebugCounters() {
    const debug = diagnostics.current;
    if (debug) {
      debug.processed = debug.rejected = 0;
      debug.lastRejection = null;
    }
  }

  return { canRequestPermission, requestPermission, debugCanRequest, sensorPermission, diagnostics, reducedMotion, resetDebugCounters };
}
