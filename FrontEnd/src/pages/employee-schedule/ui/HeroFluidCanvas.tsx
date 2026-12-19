import { useEffect, useRef } from "react";
import type { HeroTheme } from "../model/heroThemes";
import type { HeroMaterialArtwork } from "../model/heroMaterialArtwork";
import { createHeroFluidRenderer, type HeroFluidSource } from "./heroFluidRenderer";
import styles from "./EmployeeScheduleHero.module.css";

type Props = { theme: HeroTheme; artwork?: HeroMaterialArtwork };
type Status = "loading" | "ready" | "paused" | "fallback" | "reduced";
type Palette = Record<string, string | undefined>;
type Size = readonly [width: number, height: number];
const minFrameGap = 31; // 30 fps on 60/120 Hz displays.
const pixelBudget = 175_000;

function color(value: string | undefined, fallBack: string): HeroFluidSource["center"] {
  const hex = value && /^#[\da-f]{6}$/i.test(value) ? value : fallBack;
  return [1, 3, 5].map(i => Number.parseInt(hex.slice(i, i + 2), 16) / 255) as HeroFluidSource["center"];
}

export function HeroFluidCanvas({ theme, artwork }: Props) {
  const element = useRef<HTMLCanvasElement>(null);
  const updateSource = useRef<(next: HeroFluidSource) => void>(() => {});
  const { src, position, tintOpacity } = artwork ?? {};

  useEffect(() => {
    const current = element.current;
    if (!current) return;
    const canvas: HTMLCanvasElement = current;

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const pullHero = canvas.closest<HTMLElement>("[data-hero-theme]");
    let pullInProgress = Boolean(pullHero?.hasAttribute("data-hero-pull"));
    let waitingForReleaseBox = false;
    let box: Size | null = null;
    let desiredBacking: Size | null = null;
    let actualBacking: Size | null = null;
    let status: Status = "loading";
    let renderer: ReturnType<typeof createHeroFluidRenderer> = null;
    let source: HeroFluidSource | null = null;
    let photo: HTMLImageElement | null = null;
    let changed = true;
    let visible = typeof IntersectionObserver === "undefined";
    let frameRequest = 0;
    let frameCount = 0;
    let seconds = 1.15;
    let lastStart = 0;
    let broken = false;
    let photoFailed = false;
    let lost = false;
    let disposed = false;

    const stop = () => {
      if (frameRequest) window.cancelAnimationFrame(frameRequest);
      frameRequest = 0;
      lastStart = 0;
    };
    const release = () => {
      renderer?.dispose();
      renderer = null;
      actualBacking = null;
      changed = true;
      if (!lost && (canvas.width > 1 || canvas.height > 1)) canvas.width = canvas.height = 1;
    };
    const show = (next: Status) => {
      if (status === next) return;
      status = next;
      canvas.dataset.heroFluidState = next;
    };
    const queue = () => {
      if (!frameRequest) frameRequest = window.requestAnimationFrame(render);
    };
    const refreshDesiredBacking = () => {
      if (!box || box[0] < 1 || box[1] < 1) {
        desiredBacking = null;
      } else {
        const [w, h] = box;
        const ratio = Math.min(window.devicePixelRatio || 1, 1.35, 620 / w, 400 / h, Math.sqrt(pixelBudget / (w * h)));
        desiredBacking = [Math.max(1, Math.floor(w * ratio)), Math.max(1, Math.floor(h * ratio))];
      }
      sync();
    };
    function sync() {
      if (disposed || !source) return;
      if (motion.matches) {
        stop();
        show("reduced");
        release();
      } else if (broken || lost || photoFailed) {
        stop();
        show("fallback");
      } else if (!visible || document.hidden) {
        stop();
        if (frameCount) show("paused");
      } else if (source.src && (!photo?.complete || !photo.naturalWidth)) {
        stop();
        show("loading");
      } else if (desiredBacking) {
        queue();
      }
    }
    function render(now: number) {
      frameRequest = 0;
      if (disposed || !source || broken || lost || photoFailed) return;
      if (motion.matches || document.hidden || !visible) { sync(); return; }
      if (lastStart && now - lastStart < minFrameGap) { queue(); return; }
      // Let CSS stretch the existing live surface. Reallocating its GPU
      // drawing buffer on every drag and rebound tick competes with scrolling.
      const dimensions = (pullInProgress || waitingForReleaseBox) && actualBacking ? actualBacking : desiredBacking;
      waitingForReleaseBox = false;
      if (!dimensions) return;
      if (!renderer) {
        try { renderer = createHeroFluidRenderer(canvas); } catch { renderer = null; }
        if (!renderer) {
          broken = true;
          show("fallback");
          return;
        }
      }
      if (changed && !renderer.apply(source, photo)) {
        broken = true;
        release();
        show("fallback");
        return;
      }
      if (changed || actualBacking?.[0] !== dimensions[0] || actualBacking[1] !== dimensions[1]) {
        renderer.resize(...dimensions);
        actualBacking = dimensions;
        changed = false;
      }
      if (lastStart) seconds += Math.min(75, now - lastStart) / 1000;
      lastStart = now;
      renderer.draw(seconds);
      frameCount++;
      // A low-frequency passive visual-test signal, not a frame callback API.
      if (frameCount === 1 || frameCount % 8 === 0) canvas.dataset.heroFluidFrame = String(frameCount);
      show("ready");
      queue();
    }
    function cancelPhoto() {
      if (!photo) return;
      photo.onload = null;
      photo.onerror = null;
      photo = null;
    }
    function contextLost(event: Event) {
      event.preventDefault();
      lost = true;
      stop();
      release();
      show("fallback");
    }
    function contextRestored() {
      lost = false;
      broken = false;
      sync();
    }
    updateSource.current = next => {
      if (next.src !== source?.src) {
        cancelPhoto();
        photoFailed = false;
        if (next.src) {
          const image = new Image();
          image.decoding = "async";
          image.onload = sync;
          image.onerror = () => { photoFailed = true; sync(); };
          photo = image;
          image.src = next.src;
        }
      }
      source = next;
      changed = true;
      frameCount = 0;
      seconds = 1.15;
      delete canvas.dataset.heroFluidFrame;
      sync();
    };

    const intersection = typeof IntersectionObserver === "undefined" ? null : new IntersectionObserver(([entry]) => {
      visible = Boolean(entry?.isIntersecting);
      sync();
    }, { threshold: .01 });
    const resize = new ResizeObserver(([entry]) => {
      if (!entry) return;
      // ResizeObserver supplies the measured box without synchronously
      // forcing layout from the drawing loop or the gesture callback.
      box = [entry.contentRect.width, entry.contentRect.height];
      refreshDesiredBacking();
    });
    const pullObserver = pullHero ? new MutationObserver(() => {
      const pulling = pullHero.hasAttribute("data-hero-pull");
      // The final layout notification can arrive after this mutation and
      // the first queued frame. Give it one paint before changing buffers.
      waitingForReleaseBox = pullInProgress && !pulling;
      pullInProgress = pulling;
      sync();
    }) : null;
    if (pullHero) pullObserver?.observe(pullHero, { attributes: true, attributeFilter: ["data-hero-pull"] });
    intersection?.observe(canvas);
    resize.observe(canvas);
    window.addEventListener("resize", refreshDesiredBacking, { passive: true });
    document.addEventListener("visibilitychange", sync);
    motion.addEventListener("change", sync);
    canvas.addEventListener("webglcontextlost", contextLost);
    canvas.addEventListener("webglcontextrestored", contextRestored);

    return () => {
      disposed = true;
      updateSource.current = () => {};
      stop();
      release();
      cancelPhoto();
      intersection?.disconnect();
      resize.disconnect();
      pullObserver?.disconnect();
      window.removeEventListener("resize", refreshDesiredBacking);
      document.removeEventListener("visibilitychange", sync);
      motion.removeEventListener("change", sync);
      canvas.removeEventListener("webglcontextlost", contextLost);
      canvas.removeEventListener("webglcontextrestored", contextRestored);
    };
  }, []);

  useEffect(() => {
    const palette = theme.style as Palette;
    const points = position?.split(" ").map(p => Number.parseFloat(p) / 100);
    const center = color(palette["--hero-theme-center"], "#6e91bd");
    const accent = color(palette["--hero-theme-accent"], "#ccdbf1");
    updateSource.current({
      material: theme.material, legacyTexture: theme.legacyTexture, src, tint: tintOpacity ?? 0, tone: theme.tone,
      focus: [Number.isFinite(points?.[0]) ? points![0] : .5, Number.isFinite(points?.[1]) ? points![1] : .5],
      center, accent,
      edge: color(palette["--hero-theme-edge"], "#385479"),
      detail: palette["--hero-theme-detail"] ? color(palette["--hero-theme-detail"], "#eff5fd")
        : accent.map((c, i) => .58 * c + .26 * center[i] + .16) as HeroFluidSource["detail"],
    });
  }, [theme, src, position, tintOpacity]);

  return <canvas ref={element} aria-hidden="true" className={styles.fluidCanvas} data-hero-fluid="" data-hero-fluid-state="loading"/>;
}
