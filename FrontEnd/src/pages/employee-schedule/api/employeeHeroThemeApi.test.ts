import { beforeEach, describe, expect, it, vi } from "vitest";
import { request } from "@shared/api/httpClient";
import { employeeHeroThemeApi } from "./employeeHeroThemeApi";

vi.mock("@shared/api/httpClient", () => ({ request: vi.fn() }));
const requestMock = vi.mocked(request);
const auto = { themeId: "auto", activeThemeId: "029", autoThemeId: "029", nextChangeAtUtc: "2026-12-19T23:00:00Z" };

describe("employee daily theme transport", () => {
  beforeEach(() => requestMock.mockReset());
  it("accepts legacy manual preferences and the server's daily preview for a manual selection", async () => {
    requestMock.mockResolvedValueOnce({ themeId: "005" }).mockResolvedValueOnce({ ...auto, themeId: "005", activeThemeId: "005" });
    expect(await employeeHeroThemeApi.read()).toMatchObject({ themeId: "005", activeThemeId: "005" });
    expect((await employeeHeroThemeApi.read()).autoThemeId).toBe("029");
  });

  it("saves only the Auto preference and trusts the returned daily theme, not a local random number", async () => {
    requestMock.mockResolvedValueOnce(auto);
    expect(await employeeHeroThemeApi.save("auto")).toEqual(auto);
    expect(requestMock).toHaveBeenCalledWith("employee/schedule/hero-theme", { method:"PUT", body:{ themeId: "auto" } });
  });

  it.each([{ themeId: "auto" }, { ...auto, activeThemeId: "163" }, { ...auto, autoThemeId: "031" }, { ...auto, nextChangeAtUtc: "invalid" }])("rejects malformed or contradictory Auto results", async invalid => {
    requestMock.mockResolvedValueOnce(invalid);
    await expect(employeeHeroThemeApi.read()).rejects.toThrow("Invalid schedule theme");
  });

  it("does not accept an unconfirmed Auto selection or send unrecognized values", async () => {
    requestMock.mockResolvedValueOnce({ themeId: "029" });
    await expect(employeeHeroThemeApi.save("auto")).rejects.toThrow("not confirmed");
    await expect(employeeHeroThemeApi.save("AUTO")).rejects.toThrow("Invalid schedule theme");
    expect(requestMock).toHaveBeenCalledTimes(1);
  });
});
