import { getLocale, t } from "@shared/i18n";

export type AnalyticsPeriod = "day" | "week" | "month" | "year" | "all" | "custom";
export type ActivityRange = {period: AnalyticsPeriod; from?: string; to?: string};
export type ChartField = "visits" | "medianSeconds" | "swaps" | "corrections";
export type ActivityBucket = {fromUtc: string; toUtc: string} & Record<ChartField, number | null>;
// Recorded workflow actions within the corresponding metrics window, not distinct requests.
type ActivityOutcome = "swapPublished" | "swapAccepted" | "swapRejectedOrCancelled" | "correctionAccepted" | "correctionRejectedOrCancelled";
export type ActivityMetrics = Record<ChartField | "totalSeconds" | "minSeconds" | "maxSeconds" | "automaticModifications" | "manualModifications", number | null>
  & {measuredSessions: number; scheduleModifications?: number | null} & Partial<Record<ActivityOutcome, number | null>>;
export type ChangeMetric = ChartField | "totalSeconds";
export type ModificationMetric = "scheduleModifications" | "automaticModifications" | "manualModifications";
export type ActivityDelta = Record<ChangeMetric, number | null> & Partial<Record<ModificationMetric, number | null>>;
export type ActivityComparisonQuality = "complete" | "recorded" | null;
export type ActivityComparison = {
  fromUtc:string; toUtc:string; previousFromUtc:string; previousToUtc:string;
  metrics:ActivityMetrics; changePercent:ActivityDelta;
  quality:Record<ChangeMetric,ActivityComparisonQuality> & Partial<Record<ModificationMetric,ActivityComparisonQuality>>;
};
export type InformationAnalyticsSummary = {
  period: AnalyticsPeriod; timeZone: string; fromUtc: string | null; toUtc: string;
  previousFromUtc: string | null; previousToUtc: string | null; metrics: ActivityMetrics;
  changePercent: ActivityDelta; comparison?: ActivityComparison | null;
  series: ActivityBucket[]; coverage: {visitsFromUtc: string | null; sessionsFromUtc: string | null; modificationsFromUtc: string | null; isPartial: boolean};
  mostVisits?: {name: string; visits: number}[];
};
type VisitsBucket = Pick<ActivityBucket, "fromUtc" | "toUtc"> & {visits: number | null};

function asDate(value: string | null | undefined) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
}

export function formatAnalyticsDate(value: string | null, timeZone: string) {
  const date = asDate(value);
  return date ? new Intl.DateTimeFormat(getLocale(), { timeZone, dateStyle: "medium" }).format(date) : null;
}

export function formatAnalyticsRange(summary: {fromUtc: string | null; toUtc: string; timeZone: string}) {
  const start = asDate(summary.fromUtc);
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
    : period === "all" || period === "year" ? { month: "short", year: "2-digit" }
      : { weekday: period === "week" && !full ? "short" : undefined, day: "numeric", month: full || period === "month" ? "short" : undefined };
  const locale=getLocale();
  const format=new Intl.DateTimeFormat(locale, {timeZone,...options});
  if(period==="week"&&!full&&locale==="en-GB") {
    const parts=format.formatToParts(start);
    return [parts.find(part=>part.type==="weekday")?.value,parts.find(part=>part.type==="day")?.value].filter(Boolean).join(" ");
  }
  return format.format(start);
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

export function getVisitsChartScale(series: {visits: number | null}[]) {
  const peak = Math.max(0, ...series.map(point => point.visits ?? 0));
  const roughStep = Math.max(1, peak / 4);
  const magnitude = 10 ** Math.floor(Math.log10(roughStep));
  const step = Math.ceil(magnitude * ([1, 2, 2.5, 5, 10].find(factor => factor * magnitude >= roughStep) ?? 10));
  return { max: 4 * step, ticks: [4, 3, 2, 1, 0].map(level => level * step) };
}

/** Table buckets are temporal bounds, not point labels. Preserve partial ends and repeated local hours. */
export function formatActivityTableInterval(bucket: ActivityBucket, timeZone: string, hourly: boolean) {
  const start=asDate(bucket.fromUtc),end=asDate(bucket.toUtc);
  if(!start||!end||end<=start)return t("Not available");
  const locale=getLocale();
  const day=new Intl.DateTimeFormat(locale,{timeZone,day:"numeric",month:"short",year:"numeric"});
  const clockOptions={timeZone,hour:"2-digit",minute:"2-digit",hourCycle:"h23"} as const;
  const minuteClock=new Intl.DateTimeFormat(locale,clockOptions);
  const localHour=(instant:Date)=>day.format(instant)+minuteClock.format(instant);
  // Europe/Warsaw repeats one hour at the autumn clock change. Mark both occurrences with a distinct offset.
  const ambiguous=(instant:Date)=>[-3600000,3600000].some(offset=>
    localHour(new Date(instant.getTime()+offset))===localHour(instant));
  const time=(instant:Date)=>new Intl.DateTimeFormat(locale,{
    ...clockOptions,...(instant.getUTCSeconds()!==0?{second:"2-digit"} as const:{}),
    ...(ambiguous(instant)?{timeZoneName:"shortOffset"} as const:{}),
  }).format(instant);
  if(hourly)return `${time(start)} – ${time(end)}`;
  const startMidnight=minuteClock.format(start)==="00:00"&&start.getUTCSeconds()===0&&start.getUTCMilliseconds()===0;
  const endMidnight=minuteClock.format(end)==="00:00"&&end.getUTCSeconds()===0&&end.getUTCMilliseconds()===0;
  if(startMidnight&&endMidnight)
    return formatAnalyticsRange({fromUtc:bucket.fromUtc,toUtc:bucket.toUtc,timeZone})??day.format(start);
  if(day.format(start)===day.format(end))
    return `${day.format(start)} · ${time(start)} – ${time(end)}`;
  const left=day.format(start)+(startMidnight?"":` · ${time(start)}`);
  return `${left} – ${day.format(end)} · ${time(end)}`;
}

export function areActivityBucketsHourly(summary: InformationAnalyticsSummary) {
  return summary.period==="day" || summary.period==="custom" && summary.series.length>0 &&
    summary.series.every(point=>Date.parse(point.toUtc)-Date.parse(point.fromUtc)<=3600000);
}

export function warsawActivityDate(value:Date|number=new Date()) {
  return new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Warsaw",year:"numeric",month:"2-digit",day:"2-digit"}).format(value);
}
export function validActivityRange(from:string,to:string,today:string) {
  const pattern=/^\d{4}-\d{2}-\d{2}$/u;
  if(!pattern.test(from)||!pattern.test(to)||from>to||to>today)return false;
  const start=Date.parse(from+"T00:00:00Z");
  const end=Date.parse(to+"T00:00:00Z");
  if(!Number.isFinite(start)||!Number.isFinite(end))return false;
  const matches=(day:string,instant:number)=>new Date(instant).toISOString().slice(0,10)===day;
  return matches(from,start)&&matches(to,end)&&(end-start)/86_400_000<366;
}

export function totalScheduleModifications(metrics:ActivityMetrics|undefined):number|null {
  if(!metrics)return null;
  if(metrics.scheduleModifications!==undefined)return metrics.scheduleModifications;
  return metrics.automaticModifications!=null&&metrics.manualModifications!=null
    ?metrics.automaticModifications+metrics.manualModifications:null;
}
