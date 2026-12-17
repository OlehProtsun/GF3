import { getLocale, t } from "@shared/i18n";

export type AnalyticsPeriod = "day" | "week" | "month" | "all";
export type AnalyticsPerson = { actorKey: string; actorRole: "employee" | "manager"; actorName: string; visits: number };
export type VisitsBucket = { fromUtc: string; toUtc: string; visits: number };

export type InformationAnalyticsSummary = {
  period: AnalyticsPeriod;
  timeZone: string;
  fromUtc: string | null;
  toUtc: string;
  recordedDataFromUtc: string | null;
  isLoggingEnabled: boolean;
  loggingAudience: "all" | "managers" | "employees";
  totalVisits: number;
  people: AnalyticsPerson[];
  visitsSeries: VisitsBucket[];
  workflowCounts: { swaps: number; corrections: number; manualShifts: number; vacations: number; availability: number; other: number };
  sessions: { medianSeconds: number | null; measuredCount: number; coverageFromUtc: string | null };
};

function asDate(value: string | null | undefined) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
}

export function formatAnalyticsDate(value: string | null, timeZone: string) {
  const date = asDate(value);
  return date ? new Intl.DateTimeFormat(getLocale(), { timeZone, dateStyle: "medium" }).format(date) : null;
}

export function formatAnalyticsRange(summary: InformationAnalyticsSummary) {
  const start = asDate(summary.fromUtc ?? summary.recordedDataFromUtc);
  const end = asDate(summary.toUtc);
  if (!start || !end || end <= start) return null;
  // The backend sends half-open ranges. Do not display the following midnight as part of the range.
  const finalInstant = new Date(end.getTime() - 1);
  const format = new Intl.DateTimeFormat(getLocale(), { timeZone: summary.timeZone, day: "numeric", month: "long", year: "numeric" });
  if (typeof format.formatRange === "function") return format.formatRange(start, finalInstant);
  const firstLabel = format.format(start);
  const lastLabel = format.format(finalInstant);
  return firstLabel === lastLabel ? firstLabel : `${firstLabel} – ${lastLabel}`;
}

export function formatAnalyticsBucket(bucket: VisitsBucket, period: AnalyticsPeriod, timeZone: string, full = false) {
  const start = asDate(bucket.fromUtc);
  if (!start) return "–";
  const options: Intl.DateTimeFormatOptions = period === "day"
    ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23", ...(full && { day: "numeric", month: "short" }) }
    : period === "all" ? { month: "short", year: "2-digit" }
      : { weekday: period === "week" && !full ? "short" : undefined, day: "numeric", month: full || period === "month" ? "short" : undefined };
  return new Intl.DateTimeFormat(getLocale(), { timeZone, ...options }).format(start);
}

export function formatAnalyticsBucketDetail(bucket: VisitsBucket, period: AnalyticsPeriod, timeZone: string) {
  const start = asDate(bucket.fromUtc);
  if (!start) return { date: "–" };
  const locale = getLocale();
  const date = new Intl.DateTimeFormat(locale, {
    timeZone, year: "numeric", month: "long", ...(period !== "all" && { day: "numeric" }),
  }).format(start);
  if (period !== "day") return { date };

  const end = asDate(bucket.toUtc);
  const options = { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" } as const;
  const clock = new Intl.DateTimeFormat(locale, options);
  const first = clock.format(start);
  if (!end || end <= start) return { date, time: first };
  const last = clock.format(end);
  if (first === last) {
    // At the daylight saving transition an hour may start and end at the same local clock time.
    const zonedClock = new Intl.DateTimeFormat(locale, { ...options, timeZoneName: "short" });
    return { date, time: `${zonedClock.format(start)} – ${zonedClock.format(end)}` };
  }
  return { date, time: `${first} – ${last}` };
}

export function formatMedianSession(seconds: number | null) {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return "—";
  const rounded = Math.round(seconds);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor(rounded / 60) % 60;
  const rest = rounded % 60;
  if (hours > 0) return t("{0} h {1} min", hours, minutes);
  if (minutes > 0) return t("{0} min {1} s", minutes, rest);
  return t("{0} s", rest);
}

export function getVisitsChartScale(series: VisitsBucket[]) {
  const peak = Math.max(0, ...series.map(point => point.visits));
  const roughStep = Math.max(1, peak / 4);
  const magnitude = 10 ** Math.floor(Math.log10(roughStep));
  const step = Math.ceil(magnitude * ([1, 2, 2.5, 5, 10].find(factor => factor * magnitude >= roughStep) ?? 10));
  return { max: 4 * step, ticks: [4, 3, 2, 1, 0].map(level => level * step) };
}
