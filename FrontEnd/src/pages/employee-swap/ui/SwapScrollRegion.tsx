import { useImperativeHandle, useLayoutEffect, useRef, useState, type HTMLAttributes, type Ref } from "react";
import styles from "./SwapScrollRegion.module.css";

type Props = HTMLAttributes<HTMLDivElement> & { scrollRef?: Ref<HTMLDivElement>; layout?: "nested" | "compact" | "independent" };

export function SwapScrollRegion({ children, className = "", scrollRef, layout = "nested", ...attributes }: Props) {
  const frameRef = useRef<HTMLDivElement>(null);
  const innerRef = useRef<HTMLDivElement | null>(null);
  const [edges, setEdges] = useState({ top: false, bottom: false });
  useImperativeHandle(scrollRef, () => innerRef.current!, []);
  useLayoutEffect(() => {
    const element = innerRef.current;
    const frame = frameRef.current;
    if (!element || !frame) return;
    const footer = layout === "compact" ? element.querySelector<HTMLElement>("footer") : null;
    const update = () => {
      const remaining = element.scrollHeight - element.clientHeight;
      const scrollable = remaining > 1 && /^(auto|scroll)$/.test(getComputedStyle(element).overflowY);
      const top = scrollable && element.scrollTop > 1;
      const bottom = scrollable && remaining - element.scrollTop > 1;
      if (layout === "compact") {
        // The compact wizard scrolls behind its sticky footer.
        const viewportBottom = element.getBoundingClientRect().top + element.clientTop + element.clientHeight;
        const overlap = footer && scrollable
          ? Math.min(element.clientHeight, Math.max(0, viewportBottom - footer.getBoundingClientRect().top))
          : 0;
        frame.style.setProperty("--swap-edge-bottom", `${overlap}px`);
      }
      setEdges(previous => previous.top === top && previous.bottom === bottom ? previous : { top, bottom });
    };
    update();
    element.addEventListener("scroll", update, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(element);
    if (footer) observer?.observe(footer);
    for (const child of element.children) observer?.observe(child);
    return () => { element.removeEventListener("scroll", update); observer?.disconnect(); };
  }, [children, layout]);
  return <div ref={frameRef} className={styles.frame} data-scroll-layout={layout} data-scroll-top={edges.top} data-scroll-bottom={edges.bottom}>
    <div {...attributes} className={`${styles.scroller} ${className}`} ref={innerRef}>{children}</div>
  </div>;
}
