import type { InformationAnalyticsSummary } from "./informationAnalytics";
// Synthetic fixture, imported by test modules only.
export const sample: InformationAnalyticsSummary = {
  period: "week", timeZone: "Europe/Warsaw", fromUtc: "2026-12-06T23:00:00Z", toUtc: "2026-12-13T23:00:00Z",
  previousFromUtc: "2026-11-29T23:00:00Z", previousToUtc: "2026-12-06T23:00:00Z",
  metrics: { visits: 15, medianSeconds: 520, swaps: 3, corrections: 4, measuredSessions: 6, totalSeconds: 3120, minSeconds: 90, maxSeconds: 1300, automaticModifications: 9, manualModifications: 2 },
  changePercent: { visits: 5, medianSeconds: null, totalSeconds: -5, swaps: 0, corrections: null },
  series: [{ fromUtc: "2026-12-06T23:00:00Z", toUtc: "2026-12-07T23:00:00Z", visits: 0, medianSeconds: null, swaps: 0, corrections: 1 },
  { fromUtc: "2026-12-07T23:00:00Z", toUtc: "2026-12-08T23:00:00Z", visits: 9, medianSeconds: 520, swaps: 3, corrections: 0 }],
  coverage: { visitsFromUtc: "2026-11-01T10:00:00Z", sessionsFromUtc: null, modificationsFromUtc: null, isPartial: false },
  mostVisits: ["Alex Morgan", "Riley Carter", "Jamie Lee", "Sam Taylor"].map((name, i) => ({ name, visits: 6 - i })),
};
