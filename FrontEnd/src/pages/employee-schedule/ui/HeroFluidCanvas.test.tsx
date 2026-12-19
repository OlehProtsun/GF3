import { render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { getHeroTheme } from "../model/heroThemes";
import { HeroFluidCanvas } from "./HeroFluidCanvas";
import { createHeroFluidRenderer } from "./heroFluidRenderer";

vi.mock("./heroFluidRenderer", () => ({ createHeroFluidRenderer: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.mocked(createHeroFluidRenderer).mockReset();
});

// Drive the browser lifecycle deterministically; the Playwright spec separately verifies real shader output.
function surface() {
  const renderer = { apply: vi.fn(() => true), resize: vi.fn(), draw: vi.fn(), dispose: vi.fn() };
  vi.mocked(createHeroFluidRenderer).mockReturnValue(renderer);
  const frames = new Map<number, FrameRequestCallback>();
  let next = 0;
  let now = 0;
  vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => { frames.set(++next, fn); return next; });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => frames.delete(id));
  vi.stubGlobal("matchMedia", () => Object.assign(new EventTarget(), { matches: false }));
  vi.stubGlobal("devicePixelRatio", 1);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  let measure!: (width: number, height: number) => void;
  let intersect!: (visible: boolean) => void;
  vi.stubGlobal("ResizeObserver", class {
    constructor(fn: (entries: { contentRect: { width: number; height: number } }[]) => void) {
      measure = (width, height) => fn([{ contentRect: { width, height } }]);
    }
    observe() {} disconnect() {}
  });
  vi.stubGlobal("IntersectionObserver", class {
    constructor(fn: (entries: { isIntersecting: boolean }[]) => void) {
      intersect = visible => fn([{ isIntersecting: visible }]);
    }
    observe() {} disconnect() {}
  });
  const result = render(<section data-hero-theme="074"><HeroFluidCanvas theme={getHeroTheme("074", "en")}/></section>);
  const canvas = result.container.querySelector("canvas")!;
  function paint() {
    const queued = [...frames.values()];
    frames.clear();
    now += 40;
    queued.forEach(fn => fn(now));
  }
  measure(300, 180);
  intersect(true);
  paint();
  expect(canvas.dataset.heroFluidState).toBe("ready");
  return { canvas, renderer, intersect, measure, paint, frames, unmount: result.unmount };
}

it("keeps painting into one GPU buffer throughout drag and rebound, then adapts to the settled size", async () => {
  const { canvas, renderer, measure, paint } = surface();
  const hero = canvas.parentElement!;
  const pull = async (value?: string) => {
    if (value) hero.setAttribute("data-hero-pull", value);
    else hero.removeAttribute("data-hero-pull");
    await Promise.resolve(); // Let the browser deliver the attribute mutation before the resize.
  };
  await pull("dragging");
  measure(300, 238); paint();
  measure(300, 282); paint();
  await pull("releasing");
  measure(300, 224); paint();
  expect(renderer.resize.mock.calls).toEqual([[300, 180]]);
  expect(renderer.draw).toHaveBeenCalledTimes(4);
  await pull();
  paint(); // A pending resize from the rebound must not allocate a transient buffer.
  expect(renderer.resize).toHaveBeenCalledTimes(1);
  measure(350, 190); paint();
  expect(renderer.resize.mock.calls).toEqual([[300, 180], [350, 190]]);
});

it("pauses offscreen, falls back on GPU loss, and repaints the selected theme after restoration", () => {
  const { canvas, renderer, intersect, paint, frames, unmount } = surface();
  intersect(false);
  expect(canvas.dataset.heroFluidState).toBe("paused");
  expect(frames.size).toBe(0);
  paint();
  expect(renderer.draw).toHaveBeenCalledTimes(1);
  intersect(true); paint();
  expect(canvas.dataset.heroFluidState).toBe("ready");
  const loss = new Event("webglcontextlost", { cancelable: true });
  canvas.dispatchEvent(loss);
  expect(loss.defaultPrevented).toBe(true);
  expect(canvas.dataset.heroFluidState).toBe("fallback");
  expect(renderer.dispose).toHaveBeenCalledOnce();
  expect(frames.size).toBe(0);
  canvas.dispatchEvent(new Event("webglcontextrestored")); paint();
  expect(createHeroFluidRenderer).toHaveBeenCalledTimes(2);
  expect(renderer.apply.mock.calls[1]).toEqual(renderer.apply.mock.calls[0]);
  expect(renderer.draw).toHaveBeenCalledTimes(3);
  expect(canvas.dataset.heroFluidState).toBe("ready");
  unmount();
  expect(renderer.dispose).toHaveBeenCalledTimes(2);
  expect(frames.size).toBe(0);
});
