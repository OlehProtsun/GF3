import type { HeroTheme, HeroThemeMaterial } from "./heroThemes";

export type HeroMaterialArtwork = Readonly<{
  src: string;
  position: string;
  tintOpacity: number;
}>;

// Share the same compact stock of GF artwork across the swatch and the live Hero.
const collections: Readonly<Record<HeroThemeMaterial, { start: number; count: number }>> = {
  glass: { start: 113, count: 2 },
  lava: { start: 123, count: 2 },
  mercury: { start: 133, count: 4 },
  ink: { start: 143, count: 2 },
  gradient: { start: 153, count: 2 },
};
const focalPoints = ["50% 50%", "62% 44%", "40% 58%", "54% 37%", "35% 48%", "71% 67%", "44% 34%", "63% 59%", "51% 69%", "37% 33%"] as const;

export function getHeroMaterialArtwork(theme: Pick<HeroTheme, "id" | "material">): HeroMaterialArtwork | undefined {
  if (!theme.material || !/^[0-9]{3}$/.test(theme.id) || theme.id.length !== 3) return;
  const { start, count } = collections[theme.material];
  const index = Number(theme.id) - start;
  if (index < 0 || index >= focalPoints.length) return;
  return {
    src: "/hero-materials/" + theme.material + "-" + index % count + ".webp",
    position: focalPoints[index],
    tintOpacity: index < count ? 0.14 : 0.31,
  };
}
