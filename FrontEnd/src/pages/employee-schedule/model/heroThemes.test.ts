import { describe, expect, it } from "vitest";
import { getHeroTheme, getHeroThemes, isHeroThemeId } from "./heroThemes";

describe("GF schedule theme atlas", () => {
  it.each(["uk", "pl", "en"])("contains all 162 independently selectable designs in %s", (locale) => {
    const all = getHeroThemes(locale);
    expect(all).toHaveLength(163);
    expect(all[0].id).toBe("default");
    expect(all[0].style).toEqual({});
    expect(new Set(all.slice(1).map((theme) => theme.preview)).size).toBe(162);
    expect(new Set(all.slice(1).map((theme) => theme.group)).size).toBe(17);
    expect(new Set(all.slice(1).map((theme) => theme.texture)).size).toBe(20);
    expect(all.slice(1).map((theme) => theme.id)).toEqual(Array.from({ length: 162 }, (_, index) => String(index + 1).padStart(3, "0")));
  });

  it("keeps the approved atlas numbers and hydrates localized names", () => {
    expect(getHeroTheme("022", "uk").name).toBe("Хвоя з шампанським");
    expect(getHeroTheme("071", "pl").name).toBe("Czarny onyks");
    expect(getHeroTheme("097", "en").name).toBe("Marble mint");
    expect(getHeroTheme("071").tone).toBe("dark");
    expect(getHeroTheme("097").tone).toBe("light");
  });

  it.each(["uk", "pl", "en"] as const)("appends two six-theme collections with localized names in %s", (locale) => {
    const all = getHeroThemes(locale);
    const newThemes = all.slice(101, 113);
    const light = newThemes.slice(0, 6), dark = newThemes.slice(6);
    const languageIndex = ["uk", "pl", "en"].indexOf(locale);
    expect([light[0].name, dark[0].name, dark[5].name]).toEqual([
      ["Айвовий шовк","Pigwowy jedwab","Quince silk"][languageIndex],
      ["Чорнильне сяйво","Atramentowa zorza","Aurora ink"][languageIndex],
      ["Позолочений обсидіан","Złocony obsydian","Gilded obsidian"][languageIndex],
    ]);
    expect(light.every(theme => theme.group === light[0].group && theme.tone === "light")).toBe(true);
    expect(dark.every(theme => theme.group === dark[0].group && theme.tone === "dark")).toBe(true);
    expect(light[0].group).not.toBe(dark[0].group);
    expect(newThemes.every(theme => isHeroThemeId(theme.id) && getHeroTheme(theme.id, locale) === theme)).toBe(true);
  });

  it("uses each numbered design's own palette for its animated layers", () => {
    for (const theme of getHeroThemes("en").slice(1)) {
      const style = theme.style as Record<string, string>;
      const colors = ["center", "edge", "accent"].map(key => style[`--hero-theme-${key}`]);
      expect(colors[0]).toBe(style["--hero-theme-base"]);
      for (const color of colors) {
        expect(color).toMatch(/^#[0-9a-f]{6}$/i);
        expect(theme.preview).toContain(color);
      }
    }
  });

  it("keeps the muted text readable against the center, edge and accent of every new palette", () => {
    const luminance = (hex: string) => [0.2126, 0.7152, 0.0722].reduce((sum, weight, i) => {
      const channel = parseInt(hex.slice(1 + i * 2, 3 + i * 2), 16) / 255;
      return sum + weight * (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
    }, 0);
    for (const theme of getHeroThemes("en").slice(101, 113)) {
      const style = theme.style as Record<string, string>;
      const text = luminance(style["--hero-theme-muted"]);
      for (const key of ["center", "edge", "accent"]) {
        const swatch = luminance(style[`--hero-theme-${key}`]);
        expect((Math.max(text, swatch) + 0.05) / (Math.min(text, swatch) + 0.05), theme.id + ": " + key).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each(["uk", "pl", "en"] as const)("appends exactly 50 distinct materials in localized collections in %s", (locale) => {
    const all = getHeroThemes(locale);
    const previous = all.slice(0, 113);
    const fluid = all.slice(113);
    const labels = new Set(previous.map(theme => theme.name.toLocaleLowerCase(locale)));
    expect(previous.every(theme => theme.material === undefined)).toBe(true);
    expect(fluid).toHaveLength(50);
    expect(new Set(fluid.map(theme => theme.group)).size).toBe(5);
    expect(new Set(fluid.map(theme => theme.preview.replace(/#[\da-f]{6,8}/gi, "#COLOR"))).size).toBe(50);
    expect(fluid.every(theme => isHeroThemeId(theme.id) && getHeroTheme(theme.id, locale) === theme)).toBe(true);
    for (const [i, material] of (["glass", "lava", "mercury", "ink", "gradient"] as const).entries()) {
      const designs = fluid.slice(i * 10, i * 10 + 10);
      expect(designs.every(theme => theme.material === material && theme.group === designs[0].group)).toBe(true);
      for (const theme of designs) {
        const label = theme.name.toLocaleLowerCase(locale);
        expect(labels.has(label), theme.id + ": " + theme.name).toBe(false);
        labels.add(label);
      }
    }
  });

  it("uses self-contained liquid surfaces with color and angle values for every new theme", () => {
    for (const theme of getHeroThemes("en").slice(113)) {
      const style = theme.style as Record<string, string>;
      const detail = style["--hero-theme-detail"];
      expect(style["--hero-theme-angle"]).toMatch(/^\d{1,3}deg$/);
      expect(parseInt(style["--hero-theme-angle"], 10)).toBeLessThan(360);
      expect(detail).toMatch(/^#[\da-f]{6}$/i);
      expect(theme.preview).toContain(detail);
      expect(theme.preview).toContain("radial-gradient(");
      expect(theme.preview).not.toContain("url(");
      expect(style["--hero-theme-gradient"]).toBe(theme.preview);
    }
    const mercury = getHeroTheme("133");
    expect(mercury.preview).toContain("#ffffffeb");
    expect(mercury.preview).toContain("#171e29");
  });

  it("rejects malformed or out-of-range preferences and falls back safely", () => {
    for (const raw of ["000", "163", "999", "1", "\uff11\uff10\uff11", " 001", "001\n", "Default", "__proto__", null, 1]) {
      expect(isHeroThemeId(raw)).toBe(false);
    }
    expect(getHeroTheme("obsolete")).toBe(getHeroTheme("default"));
  });
});
