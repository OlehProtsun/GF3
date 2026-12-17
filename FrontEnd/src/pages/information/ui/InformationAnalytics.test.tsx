import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { informationAnalyticsApi } from "../api/informationAnalyticsApi";
import { formatAnalyticsBucketDetail, formatAnalyticsRange, type InformationAnalyticsSummary } from "../model/informationAnalytics";
import { InformationAnalytics } from "./InformationAnalytics";

const week: InformationAnalyticsSummary = {
  period: "week", timeZone: "Europe/Warsaw", fromUtc: "2026-12-06T23:00:00Z", toUtc: "2026-12-13T23:00:00Z",
  recordedDataFromUtc: "2026-11-30T10:00:00Z", isLoggingEnabled: true, loggingAudience: "all", totalVisits: 15,
  people: [ "Alex Morgan", "Riley Carter", "Jamie Lee", "Sam Taylor" ].map((actorName, index) =>
    ({ actorKey: `employee:${index + 1}`, actorRole: "employee", actorName, visits: 6 - index })),
  visitsSeries: [
    { fromUtc: "2026-12-06T23:00:00Z", toUtc: "2026-12-07T23:00:00Z", visits: 6 },
    { fromUtc: "2026-12-07T23:00:00Z", toUtc: "2026-12-08T23:00:00Z", visits: 9 },
  ],
  workflowCounts: { swaps: 3, corrections: 4, manualShifts: 8, vacations: 1, availability: 5, other: 2 },
  sessions: { medianSeconds: 520, measuredCount: 6, coverageFromUtc: "2026-12-07T10:00:00Z" },
};
const container = () => within(screen.getByRole("region", { name: "App activity" }));
function renderAnalytics() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <InformationAnalytics />
  </QueryClientProvider>);
}

beforeEach(() => setLanguage("en"));
afterEach(() => vi.restoreAllMocks());

test("uses Warsaw calendar labels and does not include the exclusive next midnight", () => {
  expect(formatAnalyticsRange(week)).toMatch(/7\s*[–-]\s*13 December 2026/);
  expect(formatAnalyticsRange({ ...week, fromUtc: "2026-03-28T23:00:00Z", toUtc: "2026-03-29T22:00:00Z" })).toBe("29 March 2026");
  expect(formatAnalyticsRange({ ...week, fromUtc: null, recordedDataFromUtc: null })).toBeNull();
});

test("shows sourced metrics and rankings, with the selected period independently fetched", async () => {
  const mock = vi.spyOn(informationAnalyticsApi, "read").mockImplementation(async period =>
    period === "week" ? week : { ...week, period, totalVisits: 23, people: [], sessions: { medianSeconds: null, measuredCount: 0, coverageFromUtc: null } });
  const user = userEvent.setup();
  renderAnalytics();
  expect(await container().findByText("8 min 40 s", { exact: false })).toBeVisible();
  expect(container().getByRole("button", { name: "Week", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(within(container().getByRole("region", { name: "Most visits" })).getAllByRole("listitem")).toHaveLength(3);
  await user.click(container().getByRole("button", { name: "Show all people" }));
  expect(container().getByText("Sam Taylor")).toBeVisible();
  await user.click(container().getByText("View chart data"));
  expect(container().getByRole("table").querySelectorAll("tbody tr")).toHaveLength(2);
  await user.click(container().getByRole("button", { name: "Day", exact: true }));
  expect(mock).toHaveBeenLastCalledWith("day", expect.anything());
  expect(await container().findByText("23", { exact: true })).toBeVisible();
  expect(container().queryByText("Sam Taylor")).not.toBeInTheDocument();
  expect(container().getByText("No measured sessions in this period.")).toBeVisible();
  expect(container().getByRole("button", { name: "Day", exact: true })).toHaveAttribute("aria-pressed", "true");
});

test("does not turn a missing session measurement or an unrecorded visit history into zero", async () => {
  vi.spyOn(informationAnalyticsApi, "read").mockResolvedValue({
    ...week, recordedDataFromUtc: null, people: [], totalVisits: 0, visitsSeries: [], loggingAudience: "employees",
    sessions: { medianSeconds: null, measuredCount: 0, coverageFromUtc: null },
  });
  renderAnalytics();
  expect(await container().findByText("No measured sessions in this period.")).toBeVisible();
  expect(container().getByText("Recorded visits").parentElement?.querySelector("dd")).toHaveTextContent("—");
  expect(container().getByText("Median session duration").parentElement?.querySelector("dd")).toHaveTextContent("—");
  expect(container().getByText("Shift Swaps").parentElement?.querySelector("dd")).toHaveTextContent("3");
  expect(container().getByText("Visit history may be incomplete while logging is paused or limited.")).toBeVisible();
});

test("isolates an analytics error and allows retry", async () => {
  const mock = vi.spyOn(informationAnalyticsApi, "read").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(week);
  const user = userEvent.setup();
  renderAnalytics();
  expect(await container().findByRole("alert")).toHaveTextContent("Could not load activity summary.");
  await user.click(container().getByRole("button", { name: "Retry" }));
  expect(await container().findByText("Alex Morgan")).toBeVisible();
  expect(mock).toHaveBeenCalledTimes(2);
});

test("formats the real Warsaw hour interval, including repeated autumn hours and calendar days", () => {
  const hour = { fromUtc: "2026-12-12T23:00:00Z", toUtc: "2026-12-13T00:00:00Z", visits: 0 };
  expect(formatAnalyticsBucketDetail(hour, "day", "Europe/Warsaw"))
    .toEqual({ date: "13 December 2026", time: "00:00 – 01:00" });
  expect(formatAnalyticsBucketDetail(hour, "all", "Europe/Warsaw")).toEqual({ date: "December 2026" });
  const autumn = { fromUtc: "2026-10-25T00:00:00Z", toUtc: "2026-10-25T01:00:00Z", visits: 2 };
  const time = formatAnalyticsBucketDetail(autumn, "day", "Europe/Warsaw").time;
  const [first, second] = time!.split(" – ");
  expect(first).toContain("02:00");
  expect(second).toContain("02:00");
  expect(first).not.toEqual(second);
});

test("supports keyboard chart exploration, shows a measured zero, and resets when changing period", async () => {
  vi.spyOn(informationAnalyticsApi, "read").mockImplementation(async period => ({
    ...week, period, visitsSeries: [{ ...week.visitsSeries[0], visits: 0 }, week.visitsSeries[1]],
  }));
  const user = userEvent.setup();
  renderAnalytics();
  const chart = await container().findByRole("group", { name: /Visits by day: 15 recorded visits/ });
  chart.focus();
  expect(await container().findByRole("tooltip")).toHaveTextContent("7 December 2026Recorded visits0");
  await user.keyboard("{ArrowRight}");
  expect(container().getByRole("tooltip")).toHaveTextContent("8 December 2026Recorded visits9");
  await user.keyboard("{Home}");
  expect(container().getByRole("tooltip")).toHaveTextContent("Recorded visits0");
  await user.keyboard("{End}");
  expect(container().getByRole("tooltip")).toHaveTextContent("Recorded visits9");
  await user.keyboard("{Escape}");
  expect(container().queryByRole("tooltip")).not.toBeInTheDocument();
  expect(chart).toHaveFocus();
  await user.keyboard("{ArrowRight}");
  expect(container().getByRole("tooltip")).toHaveTextContent("Recorded visits0");
  await user.click(container().getByRole("button", { name: "Day", exact: true }));
  expect(await container().findByRole("group", { name: /Visits by hour/ })).toBeVisible();
  expect(container().queryByRole("tooltip")).not.toBeInTheDocument();
});
