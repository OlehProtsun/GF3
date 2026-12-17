/// <reference types="vite-plugin-svgr/client" />
import MatrixSwapGlyph from "./swap-sync.svg?react";
import type { IconProps } from "./createIcon";

export function SwapOffersIcon({ size = 22, title, ...props }: IconProps) {
  return (
    <MatrixSwapGlyph
      width={size}
      height={size}
      aria-hidden={title ? undefined : true}
      aria-label={title}
      role={title ? "img" : "presentation"}
      focusable="false"
      {...props}
    />
  );
}
