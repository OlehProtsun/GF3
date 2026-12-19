import { describe, expect, it } from "vitest";
import { getHeroMaterialArtwork } from "./heroMaterialArtwork";
import { getHeroTheme, getHeroThemes } from "./heroThemes";

describe("GF material artwork mapping", () => {
  it("uses the four authored metals in order and reuses them across the collection", () => {
    expect(["133", "134", "135", "136", "137", "142"].map(id => getHeroMaterialArtwork(getHeroTheme(id))?.src)).toEqual([
      "/hero-materials/mercury-0.webp",
      "/hero-materials/mercury-1.webp",
      "/hero-materials/mercury-2.webp",
      "/hero-materials/mercury-3.webp",
      "/hero-materials/mercury-0.webp",
      "/hero-materials/mercury-1.webp",
    ]);
  });

  it("provides 50 language-invariant crops over 12 shared assets while keeping old themes untouched", () => {
    const all = getHeroThemes("en");
    expect(all.slice(0, 113).every(theme => getHeroMaterialArtwork(theme) === undefined)).toBe(true);
    const images = all.slice(113).map(theme => getHeroMaterialArtwork(theme));
    expect(images.every(Boolean)).toBe(true);
    expect(new Set(images.map(image => image?.src)).size).toBe(12);
    expect(new Set(images.map(image => image?.src + ":" + image?.position)).size).toBe(50);
    for (const locale of ["uk", "pl"]) {
      expect(getHeroThemes(locale).slice(113).map(getHeroMaterialArtwork)).toEqual(images);
    }
  });

  it("does not construct asset paths for inconsistent or out-of-range IDs", () => {
    for (const id of ["default", "112", "123", "999", "11", "113\n"]) {
      expect(getHeroMaterialArtwork({ id, material: "glass" })).toBeUndefined();
    }
  });
});
