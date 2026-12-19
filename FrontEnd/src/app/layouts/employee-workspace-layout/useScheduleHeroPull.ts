import { useEffect, type RefObject } from "react";

const mobileSchedule = "(max-width: 430px) and (pointer: coarse)";
const gestureSlop = 7;
const quietTopMs = 120;
const maxPull = 112;
const returnMs = 320;
const pullProperty = "--employee-schedule-hero-pull";
const paddingProperty = "--employee-schedule-hero-padding";
const control = "button, a, input, select, textarea, summary, [contenteditable]:not([contenteditable=false]), [role=button], [role=link]";
const openModal = "dialog[open], [role=dialog][aria-modal=true]";
const heroSelector = "[data-hero-theme]";
type Gesture = { id: number; x: number; y: number; claimed: boolean };

/** A separate elastic pull on the resting Hero. Native scrolling never needs to share the gesture. */
export function useScheduleHeroPull(layoutRef: RefObject<HTMLDivElement | null>, enabled: boolean) {
  useEffect(() => {
    const layout = layoutRef.current;
    if (!enabled || !layout || typeof window.matchMedia !== "function") return;
    const mobile = window.matchMedia(mobileSchedule);
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let gesture: Gesture | null = null;
    let touchSurface: HTMLElement | null = null;
    let hero: HTMLElement | null = null;
    let frame = 0;
    let timeout = 0;
    let stretch = 0;
    let lastNativeScroll = Number.NEGATIVE_INFINITY;

    // Safari can report negative scroll during rubber-banding. That is moving, not a resting top.
    const atTop = () => Math.abs(window.scrollY) <= .5;
    const atRest = () => atTop() && performance.now() - lastNativeScroll >= quietTopMs;
    const noteScroll = () => { lastNativeScroll = performance.now(); };
    const disarm = () => {
      touchSurface?.removeEventListener("touchmove", move);
      touchSurface = null;
      gesture = null;
    };
    const reset = () => {
      disarm();
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timeout);
      frame = timeout = 0;
      stretch = 0;
      hero?.removeAttribute("data-hero-pull");
      hero?.style.removeProperty(pullProperty);
      hero?.style.removeProperty(paddingProperty);
      hero = null;
    };
    const paint = () => {
      frame = 0;
      hero?.style.setProperty(pullProperty, stretch.toFixed(2) + "px");
    };
    const release = () => {
      disarm();
      if (!hero || hero.dataset.heroPull !== "dragging") return;
      if (reducedMotion.matches || stretch < 1) {
        reset();
        return;
      }
      window.cancelAnimationFrame(frame);
      paint();
      // Commit the last deliberately dragged padding before setting its return target.
      hero.getBoundingClientRect();
      hero.dataset.heroPull = "releasing";
      stretch = 0;
      paint();
      timeout = window.setTimeout(reset, returnMs);
    };
    function move(event: TouchEvent) {
      if (!gesture || !touchSurface) return;
      const finger = event.touches[0];
      if (event.touches.length !== 1 || finger.identifier !== gesture.id || !event.cancelable ||
          !atTop() || document.querySelector(openModal)) {
        release();
        return;
      }
      const dx = Math.abs(finger.clientX - gesture.x), dy = finger.clientY - gesture.y;
      if (!gesture.claimed) {
        if (!atRest() || dy < -gestureSlop || (dx > gestureSlop && dx >= Math.abs(dy))) {
          disarm();
          return;
        }
        if (dy < gestureSlop || dy < dx * 1.25) return;

        hero = touchSurface;
        // Capture the existing responsive and safe-area padding once per deliberate pull.
        hero.style.setProperty(paddingProperty, window.getComputedStyle(hero).paddingTop);
        hero.dataset.heroPull = "dragging";
        gesture.claimed = true;
      }
      event.preventDefault();
      stretch = maxPull * (1 - Math.exp(-Math.max(0, dy - gestureSlop) / 176));
      if (!frame) frame = window.requestAnimationFrame(paint);
    }
    const start = (event: TouchEvent) => {
      if (event.touches.length !== 1) {
        release();
        return;
      }
      // A new native gesture should not overlap a previous deliberate pull's return animation.
      if (hero || gesture) reset();
      if (!mobile.matches || !atRest() || (window.visualViewport?.scale ?? 1) > 1.01 ||
          !(event.target instanceof Element) || event.target.closest(control) || document.querySelector(openModal)) return;
      const card = event.target.closest<HTMLElement>(heroSelector);
      if (!card || !layout.contains(card)) return;

      const finger = event.touches[0];
      gesture = { id: finger.identifier, x: finger.clientX, y: finger.clientY, claimed: false };
      touchSurface = card;
      // The scrolling document never carries a non-passive move listener. Only a fresh touch
      // that began on decorative Hero content after scroll settled can earn one temporarily.
      card.addEventListener("touchmove", move, { passive: false });
    };

    layout.addEventListener("touchstart", start, { passive: true });
    layout.addEventListener("touchend", release, { passive: true });
    layout.addEventListener("touchcancel", release, { passive: true });
    window.addEventListener("scroll", noteScroll, { passive: true });
    mobile.addEventListener("change", reset);
    return () => {
      layout.removeEventListener("touchstart", start);
      layout.removeEventListener("touchend", release);
      layout.removeEventListener("touchcancel", release);
      window.removeEventListener("scroll", noteScroll);
      mobile.removeEventListener("change", reset);
      reset();
    };
  }, [enabled, layoutRef]);
}
