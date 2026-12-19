import { describe, expect, it } from "vitest";
import { getHeroTheme, getHeroThemes, isHeroThemeId } from "./heroThemes";

describe("GF schedule theme atlas", () => {
  it.each(["uk", "pl", "en"])("contains all 100 independently selectable designs in %s", (locale) => {
    const all = getHeroThemes(locale);
    expect(all).toHaveLength(101);
    expect(all[0].id).toBe("default");
    expect(all[0].style).toEqual({});
    expect(new Set(all.slice(1).map((theme) => theme.preview)).size).toBe(100);
    expect(new Set(all.slice(1).map((theme) => theme.group)).size).toBe(10);
    expect(new Set(all.slice(1).map((theme) => theme.texture)).size).toBe(12);
    expect(all.slice(1).map((theme) => theme.id)).toEqual(Array.from({ length: 100 }, (_, index) => String(index + 1).padStart(3, "0")));
  });

  it("keeps the approved atlas numbers and hydrates localized names", () => {
    expect(getHeroTheme("022", "uk").name).toBe("Хвоя з шампанським");
    expect(getHeroTheme("071", "pl").name).toBe("Czarny onyks");
    expect(getHeroTheme("097", "en").name).toBe("Marble mint");
    expect(getHeroTheme("071").tone).toBe("dark");
    expect(getHeroTheme("097").tone).toBe("light");
  });

  it("rejects malformed or out-of-range preferences and falls back safely", () => {
    for (const raw of ["000", "101", "1", " 001", "001\n", "Default", "__proto__", null, 1]) {
      expect(isHeroThemeId(raw)).toBe(false);
    }
    expect(getHeroTheme("obsolete")).toBe(getHeroTheme("default"));
  });
});
