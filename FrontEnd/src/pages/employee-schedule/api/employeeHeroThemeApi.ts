import { request } from "@shared/api/httpClient";
import { isHeroThemeId } from "../model/heroThemes";

const path = "employee/schedule/hero-theme";

function parseTheme(response: { themeId?: unknown } | null): string {
  if (!isHeroThemeId(response?.themeId)) throw new Error("Invalid schedule theme response.");
  return response.themeId;
}

export const employeeHeroThemeApi = {
  async read(signal?: AbortSignal): Promise<string> {
    return parseTheme(await request<{ themeId?: unknown }>(path, { signal }));
  },
  async save(themeId: string): Promise<string> {
    if (!isHeroThemeId(themeId)) throw new Error("Invalid schedule theme.");
    const saved = parseTheme(await request<{ themeId?: unknown }>(path, { method: "PUT", body: { themeId } }));
    if (saved !== themeId) throw new Error("Schedule theme was not confirmed.");
    return saved;
  },
};
