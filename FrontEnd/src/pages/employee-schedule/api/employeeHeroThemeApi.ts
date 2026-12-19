import { request } from "@shared/api/httpClient";
import { isHeroThemeId } from "../model/heroThemes";

const path = "employee/schedule/hero-theme";
export const AUTO_HERO_THEME_ID = "auto";

type Response = { themeId?: unknown; activeThemeId?: unknown; autoThemeId?: unknown; nextChangeAtUtc?: unknown };
export type HeroPreference = { themeId: string; activeThemeId: string; autoThemeId?: string; nextChangeAtUtc?: string };

function parseTheme(response: Response | null): HeroPreference {
  const selected = response?.themeId;
  const auto = selected === AUTO_HERO_THEME_ID;
  if (!response || (!auto && !isHeroThemeId(selected))) throw new Error("Invalid schedule theme response.");
  // Older manual-only servers respond with just themeId.
  const active = response.activeThemeId ?? (auto ? undefined : selected);
  const daily = response.autoThemeId;
  const expiry = response.nextChangeAtUtc;
  if (!isHeroThemeId(active) || (!auto && active !== selected) ||
      (daily !== undefined && (!isHeroThemeId(daily) || daily === "default")) ||
      (auto && (active === "default" || daily !== active || !expiry)) ||
      (expiry !== undefined && (typeof expiry !== "string" || !Number.isFinite(Date.parse(expiry))))) {
    throw new Error("Invalid schedule theme response.");
  }
  return { themeId: selected as string, activeThemeId: active, autoThemeId: daily, nextChangeAtUtc: expiry };
}

export const employeeHeroThemeApi = {
  async read(signal?: AbortSignal): Promise<HeroPreference> {
    return parseTheme(await request<Response>(path, { signal }));
  },
  async save(themeId: string): Promise<HeroPreference> {
    if (themeId !== AUTO_HERO_THEME_ID && !isHeroThemeId(themeId)) throw new Error("Invalid schedule theme.");
    const saved = parseTheme(await request<Response>(path, { method: "PUT", body: { themeId } }));
    if (saved.themeId !== themeId) throw new Error("Schedule theme was not confirmed.");
    return saved;
  },
};
