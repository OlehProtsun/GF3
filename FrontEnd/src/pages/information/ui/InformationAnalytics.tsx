import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import { getLocale, t } from "@shared/i18n";
import { AvailabilityIcon, ClockIcon, EmployeeIcon, GroupIcon, PencilIcon, ScheduleDetailsIcon, StatisticsIcon, SwapOffersIcon } from "@shared/ui/icons";
import { useInformationAnalyticsQuery } from "../api/informationAnalyticsApi";
import { formatAnalyticsBucket, formatAnalyticsBucketDetail, formatAnalyticsDate, formatAnalyticsRange, formatMedianSession, getVisitsChartScale,
  type AnalyticsPeriod, type InformationAnalyticsSummary } from "../model/informationAnalytics";
import styles from "./InformationAnalytics.module.css";

const periods = { day: () => t("Day"), week: () => t("Week"), month: () => t("Month"), all: () => t("All recorded time") } as const;
const periodValues = Object.keys(periods) as AnalyticsPeriod[];
const chartTitles = { day: () => t("Visits by hour"), week: () => t("Visits by day"), month: () => t("Visits by day"), all: () => t("Visits over time") } as const;
const workflowLabels = { availability: () => t("Availability"), manualShifts: () => t("Manual shifts"), vacations: () => t("Vacations"), other: () => t("Other recorded actions") } as const;
const workflowKeys = Object.keys(workflowLabels) as Array<keyof typeof workflowLabels>;
type NumericFormat = (value: number) => string;
type ActivePoint = { index: number; source: "pointer" | "touch" | "keyboard" };
const plotWidth = 600;
const plotHeight = 124;
const plotInset = 7;

function closestBucket(clientX: number, rect: DOMRect, length: number) {
  if (length <= 1 || rect.width <= 0) return 0;
  const x = (clientX - rect.left) * plotWidth / rect.width;
  return Math.max(0, Math.min(length - 1, Math.round((x - plotInset) * (length - 1) / (plotWidth - 2 * plotInset))));
}

function Metric({ icon, label, value, note, tone }: {
  icon: ReactNode; label: string; value: string; note?: string; tone: "teal" | "blue" | "violet";
}) {
  return <div className={styles.metric} data-tone={tone}>
    <dt><span className={styles.metricIcon} aria-hidden="true">{icon}</span>{label}</dt>
    <dd>{value}{note && <span className={styles.metricHint}>{note}</span>}</dd>
  </div>;
}

function VisitChart({ summary, formatNumber, hasVisitData }: {
  summary: InformationAnalyticsSummary; formatNumber: NumericFormat; hasVisitData: boolean;
}) {
  const chartId = useId();
  const canvasRef = useRef<HTMLDivElement>(null);
  const pointerType = useRef("");
  const [active, setActive] = useState<ActivePoint | null>(null);
  const series = summary.visitsSeries;
  const { max, ticks } = getVisitsChartScale(series);
  const x = (index: number) => series.length <= 1 ? plotWidth / 2 : plotInset + index * (plotWidth - 2 * plotInset) / (series.length - 1);
  const y = (visits: number) => 117 - visits * 110 / max;
  const path = series.map((bucket, index) => `${index === 0 ? "M" : "L"} ${x(index)} ${y(bucket.visits)}`).join(" ");
  const area = series.length > 1 ? `${path} L ${x(series.length - 1)} 117 L ${x(0)} 117 Z` : "";
  const tickIndexes = new Set(Array.from({ length: Math.min(7, series.length) }, (_, index) =>
    Math.round(index * (series.length - 1) / Math.max(1, Math.min(6, series.length - 1)))));
  const title = chartTitles[summary.period]();
  const bucket = active ? series[active.index] : undefined;
  const detail = bucket && formatAnalyticsBucketDetail(bucket, summary.period, summary.timeZone);
  const activeX = active ? x(active.index) : 0;
  const activeY = bucket ? y(bucket.visits) : 0;
  const hasTouchTooltip = active?.source === "touch";

  useEffect(() => {
    if (!hasTouchTooltip) return;
    const dismissOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !canvasRef.current?.contains(event.target)) setActive(null);
    };
    document.addEventListener("pointerdown", dismissOutside);
    return () => document.removeEventListener("pointerdown", dismissOutside);
  }, [hasTouchTooltip]);

  const explore = (clientX: number, rect: DOMRect, source: ActivePoint["source"]) => {
    const index = closestBucket(clientX, rect, series.length);
    setActive(current => current?.index === index && current.source === source ? current : { index, source });
  };

  const handleKeys = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape" && active) {
      event.preventDefault();
      event.stopPropagation();
      setActive(null);
    } else if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      const last = series.length - 1;
      const next = event.key === "Home" ? 0 : event.key === "End" ? last : active
        ? Math.max(0, Math.min(last, active.index + (event.key === "ArrowRight" ? 1 : -1)))
        : event.key === "ArrowRight" ? 0 : last;
      setActive({ index: next, source: "keyboard" });
    }
  };

  return <section className={styles.insight} aria-labelledby={`${chartId}-heading`}>
    <h3 id={`${chartId}-heading`}>{title}</h3>
    {!hasVisitData || series.length === 0 ? <p className={styles.empty}>{t("No recorded visits in this period.")}</p> : <>
      <div className={styles.plotShell}>
        <div className={styles.plotYAxis} aria-hidden="true">{ticks.map(tick => <span key={tick}>{formatNumber(tick)}</span>)}</div>
        <div className={styles.plot}>
          <div ref={canvasRef} className={styles.plotCanvas} role="group" tabIndex={0}
            aria-label={t("{0}: {1} recorded visits", title, formatNumber(summary.totalVisits))}
            aria-describedby={`${chartId}-help`}
            onFocus={() => setActive(current => current ?? { index: 0, source: "keyboard" })}
            onBlur={() => setActive(null)}
            onKeyDown={handleKeys}
            onPointerMove={event => {
              if (event.pointerType !== "touch") explore(event.clientX, event.currentTarget.getBoundingClientRect(), "pointer");
            }}
            onPointerLeave={() => setActive(current => current?.source === "pointer" ? null : current)}
            onPointerDown={event => { pointerType.current = event.pointerType; }}
            onClick={event => {
              if (event.detail > 0) explore(event.clientX, event.currentTarget.getBoundingClientRect(),
                pointerType.current === "touch" ? "touch" : "pointer");
            }}>
            <span id={`${chartId}-help`} className={styles.srOnly}>
              {t("Use Left and Right to explore the chart. Press Escape to close the point details.")}
            </span>
            <svg className={styles.graph} viewBox={`0 0 ${plotWidth} ${plotHeight}`} preserveAspectRatio="none" aria-hidden="true">
              <defs><linearGradient id={`${chartId}-area`} x1="0" x2="0" y1="0" y2="1" gradientUnits="objectBoundingBox">
                <stop stopColor="#2e77ff" stopOpacity=".25" /><stop offset="1" stopColor="#2e77ff" stopOpacity=".035" />
              </linearGradient></defs>
              {ticks.map(tick => <line key={tick} x1={plotInset} x2={plotWidth - plotInset} y1={y(tick)} y2={y(tick)}
                className={styles.gridLine} vectorEffect="non-scaling-stroke" />)}
              {area && <path d={area} fill={`url(#${chartId}-area)`} />}
              <path d={path} className={styles.graphLine} vectorEffect="non-scaling-stroke" />
              {bucket && <line x1={activeX} x2={activeX} y1={plotInset} y2={117} className={styles.guide} vectorEffect="non-scaling-stroke" />}
            </svg>
            {series.map((point, index) => <span key={point.fromUtc} className={styles.point} aria-hidden="true"
              data-dense={series.length > 18 || undefined} data-active={bucket && index === active?.index || undefined}
              style={{ left: `${x(index) / plotWidth * 100}%`, top: `${y(point.visits) / plotHeight * 100}%` }} />)}
            {bucket && detail && <div className={styles.tooltip} role="tooltip"
              data-side={activeX > plotWidth / 2 ? "left" : "right"}
              data-vertical={activeY > plotHeight / 2 ? "above" : "below"}
              style={{
                "--point-x": `${activeX / plotWidth * 100}%`, "--point-y": `${activeY / plotHeight * 100}%`,
              } as CSSProperties}>
              <time dateTime={bucket.fromUtc}>{detail.date}{detail.time && <span>{detail.time}</span>}</time>
              <span className={styles.tooltipValue}><span>{t("Recorded visits")}</span><strong>{formatNumber(bucket.visits)}</strong></span>
            </div>}
            <span className={styles.srOnly} aria-live="polite" aria-atomic="true">
              {active?.source === "keyboard" && bucket && detail
                ? `${detail.date} ${detail.time ?? ""}. ${t("Recorded visits: {0}", formatNumber(bucket.visits))}` : ""}
            </span>
          </div>
          <div className={styles.plotXAxis} aria-hidden="true">{series.map((bucket, index) => tickIndexes.has(index) &&
            <span key={bucket.fromUtc} data-intermediate={index !== 0 && index !== series.length - 1 && index % 2 !== 0 || undefined}
              style={{ "--tick": `${x(index) / 6}%` } as CSSProperties}>{formatAnalyticsBucket(bucket, summary.period, summary.timeZone)}</span>)}</div>
        </div>
      </div>
      <details className={styles.chartData}>
        <summary>{t("View chart data")}</summary>
        <table>
          <thead><tr><th scope="col">{t("Period")}</th><th scope="col">{t("Recorded visits")}</th></tr></thead>
          <tbody>{series.map(bucket => <tr key={bucket.fromUtc}>
            <td>{formatAnalyticsBucket(bucket, summary.period, summary.timeZone, true)}</td><td>{formatNumber(bucket.visits)}</td>
          </tr>)}</tbody>
        </table>
      </details>
    </>}
  </section>;
}

export function InformationAnalytics() {
  const headingId = useId();
  const [period, setPeriod] = useState<AnalyticsPeriod>("week");
  const [showAll, setShowAll] = useState(false);
  const query = useInformationAnalyticsQuery(period);
  const summary = query.data;
  const format = new Intl.NumberFormat(getLocale());
  const number: NumericFormat = value => format.format(value);
  const range = summary ? formatAnalyticsRange(summary) : null;
  const recordedSince = summary ? formatAnalyticsDate(summary.recordedDataFromUtc, summary.timeZone) : null;
  const measuredSince = summary ? formatAnalyticsDate(summary.sessions.coverageFromUtc, summary.timeZone) : null;
  const hasVisitData = !!summary && (summary.totalVisits > 0 ||
    !!summary.recordedDataFromUtc && Date.parse(summary.recordedDataFromUtc) < Date.parse(summary.toUtc));
  const ranking = summary && (showAll ? summary.people : summary.people.slice(0, 3));

  return <section className={styles.panel} aria-labelledby={headingId} aria-busy={query.isLoading}>
    <div className={styles.header}>
      <div className={styles.heading}>
        <span className={styles.headingIcon} aria-hidden="true"><StatisticsIcon size={28} /></span>
        <h2 id={headingId}>{t("App activity")}</h2>
      </div>
      <div className={styles.headerControls}>
        {range && <span className={styles.range} title={t("Activity timezone: {0}", summary?.timeZone)}><ScheduleDetailsIcon size={19} aria-hidden="true" />{range}</span>}
        <div className={styles.periods} role="group" aria-label={t("Activity period")}>
          {periodValues.map(value => <button key={value} type="button" aria-pressed={period === value}
            onClick={() => { setPeriod(value); setShowAll(false); }}>{periods[value]()}</button>)}
        </div>
      </div>
    </div>

    {query.isLoading ? <p role="status" className={styles.empty}>{t("Loading activity summary...")}</p> :
      query.isError || !summary ? <div className={styles.empty} role="alert">
        {t("Could not load activity summary.")} <button type="button" className={styles.secondary} onClick={() => void query.refresh()}>{t("Retry")}</button>
      </div> : <>
        <dl className={styles.metrics}>
          <Metric icon={<GroupIcon size={25} />} label={t("Recorded visits")} value={hasVisitData ? number(summary.totalVisits) : "—"} tone="teal" />
          <Metric icon={<ClockIcon size={25} />} label={t("Median session duration")} value={formatMedianSession(summary.sessions.medianSeconds)}
            note={summary.sessions.measuredCount > 0 ? t("Measured sessions: {0}", number(summary.sessions.measuredCount))
              : t("No measured sessions in this period.")} tone="violet" />
          <Metric icon={<SwapOffersIcon size={25} />} label={t("Shift Swaps")} value={number(summary.workflowCounts.swaps)} tone="blue" />
          <Metric icon={<PencilIcon size={25} />} label={t("Shift corrections")} value={number(summary.workflowCounts.corrections)} tone="violet" />
        </dl>
        <div className={styles.insights}>
          <VisitChart key={summary.period} summary={summary} formatNumber={number} hasVisitData={hasVisitData} />
          <section className={styles.insight} aria-labelledby={`${headingId}-ranking`}>
            <h3 id={`${headingId}-ranking`}>{t("Most visits")}</h3>
            {!ranking?.length ? <p className={styles.empty}>{t("No recorded visits in this period.")}</p> :
              <ol className={styles.ranking} role="list">
                {ranking.map(person => <li key={person.actorKey} title={t(person.actorRole === "manager" ? "Manager" : "Employee")}>
                  <span className={styles.personIcon} aria-hidden="true"><EmployeeIcon size={17} /></span>
                  <span className={styles.personName}>{person.actorName}</span>
                  <strong aria-label={t("Recorded visits: {0}", number(person.visits))}>{number(person.visits)}</strong>
                </li>)}
              </ol>}
            {summary.people.length > 3 && <button className={styles.secondary} type="button" aria-expanded={showAll}
              onClick={() => setShowAll(current => !current)}>{t(showAll ? "Show fewer people" : "Show all people")}</button>}
          </section>
        </div>
        <dl className={styles.workflow}>
          {workflowKeys.map(key => <div key={key} className={styles.workflowItem}>
            <dt>{key === "availability" ? <AvailabilityIcon size={19} aria-hidden="true" /> :
              key === "manualShifts" ? <SwapOffersIcon size={19} aria-hidden="true" /> : <ScheduleDetailsIcon size={19} aria-hidden="true" />}
              {workflowLabels[key]()}
            </dt><dd>{number(summary.workflowCounts[key])}</dd>
          </div>)}
        </dl>
        <div className={styles.coverage}>
          {recordedSince && <span>{t("Visit records start on {0}.", recordedSince)}</span>}
          {measuredSince && <span>{t("Session measurement began on {0}.", measuredSince)}</span>}
          {(!summary.isLoggingEnabled || summary.loggingAudience !== "all") && <span>{t("Visit history may be incomplete while logging is paused or limited.")}</span>}
          {summary.sessions.measuredCount > 0 && <span>{t("Session duration is estimated from active use.")}</span>}
        </div>
      </>}
  </section>;
}
