import { useEffect, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { useHeroOrientation } from "./useHeroOrientation";
import styles from "./EmployeeScheduleHero.module.css";

type Props = {
  heroRef: RefObject<HTMLElement | null>;
  orientation: ReturnType<typeof useHeroOrientation>;
};

const directions = {
  Left: { x: -1, y: 0 }, Right: { x: 1, y: 0 },
  Forward: { x: 0, y: -1 }, Backward: { x: 0, y: 1 }, Neutral: { x: 0, y: 0 },
};

function createRawProbe() {
  let total = 0;
  let valid = 0;
  let scripted = 0;
  let last: { alpha: number | null; beta: number | null; gamma: number | null; at: string; trusted: boolean } | null = null;
  let lastTick: number | null = null;
  const samples: number[] = [];
  const finite = (n: unknown) => typeof n === "number" && Number.isFinite(n) ? n : null;
  function trim(tick: number) {
    while (samples.length && samples[0] < tick - 1_000) samples.shift();
  }

  return {
    onEvent(event: DeviceOrientationEvent) {
      const alpha = finite(event.alpha);
      const beta = finite(event.beta);
      const gamma = finite(event.gamma);
      total++;
      if (!event.isTrusted) scripted++;
      if (beta !== null && gamma !== null) valid++;
      last = { alpha, beta, gamma, at: new Date().toISOString(), trusted: event.isTrusted };
      lastTick = performance.now();
      samples.push(lastTick);
      trim(lastTick);
    },
    read() {
      const now = performance.now();
      trim(now);
      const duration = samples.length > 1 ? samples[samples.length - 1] - samples[0] : 0;
      return {
        events: total, valid, invalid: total - valid, scripted,
        alpha: last?.alpha ?? null, beta: last?.beta ?? null, gamma: last?.gamma ?? null,
        lastSource: last ? last.trusted ? "Browser event" : "Scripted event" : null,
        lastEvent: last?.at ?? null,
        ageMs: lastTick === null ? null : Math.max(0, Math.round(now - lastTick)),
        hertz: duration > 0 ? Math.round((samples.length - 1) * 10_000 / duration) / 10 : null,
      };
    },
    reset() {
      total = valid = scripted = samples.length = 0;
      last = lastTick = null;
    },
  };
}

function environment() {
  const display = window.screen.orientation;
  const media = (query: string) => window.matchMedia?.(query)?.matches ?? null;
  const hasPermissionApi = (api: unknown) =>
    typeof (api as { requestPermission?: unknown } | undefined)?.requestPermission === "function";
  const entry = document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src;
  const filename = entry ? new URL(entry).pathname.split("/").pop() : null;
  return {
    buildId: import.meta.env.VITE_BUILD_ID || import.meta.env.VITE_GIT_SHA ||
      document.querySelector<HTMLMetaElement>('meta[name="build-id"]')?.content || filename || null,
    buildTimestamp: import.meta.env.VITE_BUILD_TIMESTAMP || import.meta.env.VITE_BUILD_TIME ||
      document.querySelector<HTMLMetaElement>('meta[name="build-timestamp"]')?.content || null,
    userAgent: navigator.userAgent,
    secureContext: window.isSecureContext,
    orientationEvents: typeof window.DeviceOrientationEvent === "function",
    motionEvents: typeof window.DeviceMotionEvent === "function",
    orientationPermissionApi: hasPermissionApi(window.DeviceOrientationEvent),
    motionPermissionApi: hasPermissionApi(window.DeviceMotionEvent),
    visibility: document.visibilityState,
    standalone: Boolean((navigator as Navigator & { standalone?: boolean }).standalone || media("(display-mode: standalone)")),
    screenType: display?.type ?? (media("(orientation: portrait)") === null ? null : media("(orientation: portrait)") ? "portrait" : "landscape"),
    screenAngle: display?.angle ?? window.orientation ?? null,
  };
}

// Read the actual projected planes. The Hero composes perspective, translate3d,
// rotateX, rotateY, then 2D scale. The matrix's third column is unaffected by scale.
function readPlane(element: Element | null, pseudo?: "::before" | "::after") {
  if (!element) return null;
  const css = getComputedStyle(element, pseudo);
  const transform = css.transform;
  let matrix: DOMMatrixReadOnly | null = null;
  if (transform && transform !== "none" && typeof DOMMatrixReadOnly !== "undefined") {
    try { matrix = new DOMMatrixReadOnly(transform); } catch { /* Keep the browser's unparsed transform. */ }
  }
  const degrees = (radians: number) => radians * 180 / Math.PI;
  return {
    transform, perspective: css.perspective, transformStyle: css.transformStyle,
    translatePx: matrix ? { x: matrix.m41, y: matrix.m42, z: matrix.m43 } : null,
    rotationDeg: matrix ? {
      x: degrees(Math.atan2(-matrix.m32, matrix.m33)),
      y: degrees(Math.atan2(matrix.m31, Math.hypot(matrix.m32, matrix.m33))),
    } : null,
    perspectivePx: matrix?.m34 ? -matrix.m33 / matrix.m34 : null,
    ...(pseudo === "::after" ? {
      reflectionAngleDeg: matrix ? degrees(Math.atan2(matrix.m12, matrix.m11)) : null,
      backgroundPosition: css.backgroundPosition,
    } : {}),
  };
}

// Grouping properties can force the used transform-style to flat. They do not
// prove a visual failure: each Hero plane also projects around its own center.
function readAncestors(hero: HTMLElement) {
  const parents = new Set<Element>(Array.from(hero.querySelectorAll(
    `.${styles.greeting}, .${styles.heading}, .${styles.day}, .${styles.shifts}`,
  )));
  for (let node: Element | null = hero; node; node = node.parentElement) parents.add(node);
  return Array.from(parents, (node, index) => {
    const css = getComputedStyle(node);
    const risks: string[] = [];
    if ([css.overflowX, css.overflowY].some(axis => axis && axis !== "visible" && axis !== "clip")) {
      risks.push("overflow: " + css.overflow);
    }
    if (css.opacity && Number(css.opacity) < 1) risks.push("opacity: " + css.opacity);
    for (const [name, neutral] of [
      ["filter", "none"], ["clip", "auto"], ["clip-path", "none"], ["isolation", "auto"],
      ["mask-image", "none"], ["-webkit-mask-image", "none"], ["mask-border-source", "none"], ["mix-blend-mode", "normal"],
    ]) {
      const value = css.getPropertyValue(name);
      if (value && value !== neutral) risks.push(name + ": " + value);
    }
    if (/\b(paint|strict|content)\b/.test(css.contain)) risks.push("contain: " + css.contain);
    if (css.contentVisibility === "hidden") risks.push("content-visibility: hidden");
    return { element: node === hero ? "Hero" : node.localName + " " + index, transformStyle: css.transformStyle, perspective: css.perspective, risks };
  });
}

function readRendering(hero: HTMLElement) {
  const css = getComputedStyle(hero);
  const material = hero.querySelector("." + styles.material);
  const clock = readPlane(hero.querySelector("." + styles.clock));
  const greeting = readPlane(hero.querySelector(`.${styles.greeting} h1`));
  const shifts = Array.from(hero.querySelectorAll(
    `.${styles.day} h2, .${styles.dayOff}, .${styles.status}, .${styles.shift}`,
  ), node => readPlane(node));
  const ancestors = readAncestors(hero);
  return {
    "--hero-tilt-x": css.getPropertyValue("--hero-tilt-x").trim() || null,
    "--hero-tilt-y": css.getPropertyValue("--hero-tilt-y").trim() || null,
    contentParallaxEnabled: [clock, greeting].every(plane => Boolean(plane?.transform && plane.transform !== "none")),
    possibleFlattening: ancestors.some(parent => parent.risks.length > 0),
    material: readPlane(material, "::before"), reflection: readPlane(material, "::after"),
    greeting, date: readPlane(hero.querySelector(`.${styles.greeting} time`)), clock,
    shiftGlass: readPlane(hero.querySelector("." + styles.shifts), "::before"),
    shiftText: shifts, ancestors,
  };
}

function takeSnapshot(
  heroRef: Props["heroRef"],
  { diagnostics, sensorPermission, reducedMotion }: Pick<Props["orientation"], "diagnostics" | "sensorPermission" | "reducedMotion">,
  raw: ReturnType<typeof createRawProbe>,
) {
  const debug = diagnostics.current;
  const live = debug?.controls?.read();
  const env = environment();
  const permission = debug?.permissionError ? "error" : sensorPermission;
  const blocked = reducedMotion ? "Reduced Motion"
    : document.hidden ? "Document hidden"
    : env.secureContext === false ? "Insecure context"
    : !env.orientationEvents ? "DeviceOrientationEvent unavailable"
    : permission === "required" || permission === "denied" || permission === "error" ? "Permission " + permission
    : !live ? "Waiting for Hero"
    : !live.visible ? "Hero outside viewport"
    : live.manual ? "Manual preview"
    : !live.listening ? "Listener detached" : null;
  return {
    capturedAt: new Date().toISOString(),
    environment: { ...env, reducedMotion, permission, permissionError: debug?.permissionError ?? null },
    raw: raw.read(),
    production: {
      listenerAttached: live?.listening ?? false, disabledReason: blocked,
      processed: debug?.processed ?? 0, rejected: debug?.rejected ?? 0, lastRejection: debug?.lastRejection ?? null,
      visible: live?.visible ?? null, manual: live?.manual ?? null, baseline: live?.baseline ?? null,
      normalized: live?.normalized ?? null, target: live?.target ?? null,
      current: live?.current ?? null, rafActive: live?.rafActive ?? false,
    },
    rendering: heroRef.current ? readRendering(heroRef.current) : null,
  };
}

function Values({ values }: { values: Record<string, unknown> }) {
  return (
    <dl className={styles.debugValues}>
      {Object.entries(values).map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value == null ? "Unavailable" : typeof value === "object" ? JSON.stringify(value, (_, n) =>
            typeof n === "number" ? Math.round(n * 10_000) / 10_000 : n) : String(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function HeroOrientationDebug(props: Props) {
  const { heroRef, orientation } = props;
  const { diagnostics, sensorPermission, reducedMotion, debugCanRequest, requestPermission } = orientation;
  const [raw] = useState(createRawProbe);
  const [snapshot, setSnapshot] = useState<ReturnType<typeof takeSnapshot> | null>(null);
  const [copyStatus, setCopyStatus] = useState("");
  const [fallback, setFallback] = useState("");

  useEffect(() => {
    if (reducedMotion || (sensorPermission !== "granted" && sensorPermission !== "unknown")) return;
    window.addEventListener("deviceorientation", raw.onEvent, { passive: true });
    return () => window.removeEventListener("deviceorientation", raw.onEvent);
  }, [raw, reducedMotion, sensorPermission]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) setSnapshot(takeSnapshot(heroRef, { diagnostics, sensorPermission, reducedMotion }, raw));
    }, 150);
    return () => window.clearInterval(timer);
  }, [heroRef, diagnostics, sensorPermission, reducedMotion, raw]);

  async function copyDiagnostics() {
    const json = JSON.stringify(takeSnapshot(heroRef, orientation, raw), null, 2);
    try {
      await navigator.clipboard.writeText(json);
      setCopyStatus("Copied");
      setFallback("");
    } catch {
      setCopyStatus("Select and copy the JSON below");
      setFallback(json);
    }
  }

  function resetCounters() {
    raw.reset();
    orientation.resetDebugCounters();
  }

  const production = snapshot?.production;
  const rendering = snapshot?.rendering;
  const blocked = reducedMotion || production?.visible === false;
  return createPortal(
    <aside className={styles.debugPanel} aria-label="Hero orientation diagnostics">
      <div className={styles.debugBar}>
        <strong>Hero diagnostics</strong>
        <button type="button" onClick={() => void copyDiagnostics()}>Copy diagnostics</button>
      </div>
      {copyStatus && <span role="status">{copyStatus}</span>}
      {fallback && (
        <textarea readOnly aria-label="Diagnostics JSON" value={fallback} onFocus={event => event.currentTarget.select()} />
      )}
      <p>{production?.disabledReason ?? (production?.listenerAttached ? "Live sensors" : "Starting...")}
        {" · "}Raw {snapshot?.raw.events ?? 0} / Processed {production?.processed ?? 0}</p>
      <details open>
        <summary>Controls</summary>
        <div className={styles.debugControls}>
          <button type="button" disabled={!debugCanRequest} onClick={() => void requestPermission()}>Enable motion sensors</button>
          {Object.entries(directions).map(([label, direction]) => (
            <button type="button" key={label} disabled={blocked}
              aria-pressed={production?.manual?.x === direction.x && production.manual.y === direction.y}
              onClick={() => diagnostics.current?.controls?.preview(direction)}>{label}</button>
          ))}
          <button type="button" disabled={blocked} onClick={() => diagnostics.current?.controls?.preview(null)}>Live sensors</button>
          <button type="button" disabled={blocked} onClick={() => diagnostics.current?.controls?.resetCalibration()}>Reset calibration</button>
          <button type="button" onClick={resetCounters}>Reset counters</button>
        </div>
      </details>
      {snapshot && <>
        <details><summary>Environment &amp; permission</summary><Values values={snapshot.environment} /></details>
        <details><summary>Raw browser events</summary><Values values={snapshot.raw} /></details>
        <details><summary>Production orientation</summary><Values values={snapshot.production} /></details>
        {rendering && (
          <details>
            <summary>Computed material &amp; 3D parallax</summary>
            <Values values={{
              "--hero-tilt-x": rendering["--hero-tilt-x"], "--hero-tilt-y": rendering["--hero-tilt-y"],
              contentParallaxEnabled: rendering.contentParallaxEnabled, possibleFlattening: rendering.possibleFlattening,
            }} />
            {Object.entries({
              Material: rendering.material, Reflection: rendering.reflection, Greeting: rendering.greeting,
              Date: rendering.date, Clock: rendering.clock, "Shift glass": rendering.shiftGlass,
              ...Object.fromEntries(rendering.shiftText.map((plane, index) => ["Shift text " + (index + 1), plane])),
            }).map(([name, plane]) => (
              <details key={name}><summary>{name}</summary>{plane ? <Values values={plane} /> : "Unavailable"}</details>
            ))}
            <details>
              <summary>Ancestor flattening risks</summary>
              {rendering.ancestors.map(parent => <Values key={parent.element} values={parent} />)}
            </details>
          </details>
        )}
      </>}
    </aside>,
    document.body,
  );
}
