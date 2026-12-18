import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { getLocale, t } from "@shared/i18n";
import { ClockIcon, GroupIcon, PencilIcon, SwapOffersIcon } from "@shared/ui/icons";
import { informationAnalyticsApi, useInformationAnalyticsQuery } from "../api/informationAnalyticsApi";
import { formatAnalyticsDate, formatAnalyticsRange, formatMedianSession, totalScheduleModifications, validActivityRange, warsawActivityDate, type ActivityRange, type ActivityComparisonQuality, type ActivityMetrics, type ChartField } from "../model/informationAnalytics";
import { ActivityChart } from "./ActivityChart";
import { ActivityDateRangeDialog } from "./ActivityDateRangeDialog";
import { ActivityDataTable } from "./ActivityDataTable";
import { activitySeries, allActivitySeriesVisible, type SeriesVisibility } from "./activitySeries";
import styles from "./InformationAnalytics.module.css";

const presets = [["day", () => t("Day")], ["week", () => t("Week")], ["month", () => t("Month")], ["year", () => t("Year")], ["all", () => t("All time")]] as const;
const display = (n: number | null | undefined) => n == null ? t("Not available") : n.toLocaleString(getLocale());
const duration = (s: number | null) => s == null ? t("Not available") : formatMedianSession(s);
function ActivityIcon({name}: {name:"chart"|"date"|"schedule"|"pdf"}) {
  if(name==="chart") return <svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true" fill="currentColor">
    <path d="M3 27h26v1.5H3zM6 17h3v8H6zM14 11h3v14h-3zM22 4h3v21h-3z"/>
  </svg>;
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {name==="pdf" ? <path d="M12 2v13m-5-5 5 5 5-5M4 16v4h16v-4"/> :
      name==="schedule" ? <path d="M6 2v4m12-4v4M3 9h18M10 21H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v3M13 21l.8-4 5.4-5.3a1.8 1.8 0 0 1 2.5 2.5L16.3 20zM18.5 12.5l2 2"/> :
      <path d="M7 2v4m10-4v4M3 9h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/>}
  </svg>;
}
function compactRange(from: string | null, to: string, timeZone: string, showCutoff=false) {
  if(!from || Date.parse(to)<=Date.parse(from)) return null;
  const end=new Date(Date.parse(to)-1);
  const dates=new Intl.DateTimeFormat(getLocale(),{day:"numeric",month:"short",year:"numeric",timeZone});
  const label=dates.formatRange(new Date(from),end);
  if(!showCutoff)return label;
  const clock=new Intl.DateTimeFormat(getLocale(),{hour:"2-digit",minute:"2-digit",hourCycle:"h23",timeZone});
  const endTime=clock.format(new Date(to));
  return endTime==="00:00"?label:label+" · "+endTime;
}
function initials(name:string) {
  const words=name.trim().split(/\s+/u).filter(Boolean);
  return [words[0],words.length>1?words.at(-1):undefined]
    .map(word=>Array.from(word??"")[0]??"").join("").toLocaleUpperCase(getLocale());
}
function Delta({value,quality,compact=false}: {
  value:number|null|undefined; quality:ActivityComparisonQuality|undefined; compact?:boolean;
}) {
  if(value==null||!quality)return compact?null:<small className={styles.noDelta}
    aria-label={t("No comparison")} title={t("A comparison needs comparable data and a non-zero previous value.")}>—</small>;
  const amount=new Intl.NumberFormat(getLocale(),{style:"percent",minimumFractionDigits:1,maximumFractionDigits:1,signDisplay:"exceptZero"}).format(value/100);
  return <small className={styles.delta} data-compact={compact} data-sign={Math.sign(value)} data-recorded={quality==="recorded"}
    title={quality==="recorded"?t("Recorded data only"):undefined}
    aria-label={quality==="recorded"?t("{0} based on recorded data only",amount):undefined}>{amount}</small>;
}
function ActionBreakdown({kind, metrics}: {kind:"swaps"|"corrections"; metrics?:ActivityMetrics}) {
  const swaps=kind==="swaps";
  return <dl className={styles.actionBreakdown}
    aria-label={swaps?t("Swap action breakdown"):t("Correction action breakdown")}>
    {swaps&&<div data-outcome="published"><dt>{t("Offers published")}</dt><dd>{display(metrics?.swapPublished)}</dd></div>}
    <div data-outcome="accepted"><dt>{t("Accepted")}</dt><dd>{display(swaps?metrics?.swapAccepted:metrics?.correctionAccepted)}</dd></div>
    <div data-outcome="closed"><dt>{t("Rejected / cancelled")}</dt><dd>{display(swaps?metrics?.swapRejectedOrCancelled:metrics?.correctionRejectedOrCancelled)}</dd></div>
  </dl>;
}
function Metric({icon,label,value,subtitle,delta,quality,tone,breakdown}: {
  icon:ReactNode;label:string;value:string;subtitle?:string;delta:number|null|undefined;
  quality:ActivityComparisonQuality|undefined;tone:string;breakdown?:ReactNode;
}) {
  return <div className={styles.compareMetric} data-tone={tone}>
    <span className={styles.tileIcon} aria-hidden="true">{icon}</span>
    <dl className={styles.metricValue}><dt>{label}</dt><dd><span>{value}</span>{subtitle!=null&&<small className={styles.metricLifetime}>{subtitle}</small>}</dd></dl>
    <Delta value={delta} quality={quality}/>
    {breakdown}
  </div>;
}
export function InformationAnalytics({ identity, system, onAuditAccess }: { identity: string; system: boolean; onAuditAccess?: (granted: boolean, staleClaim?: boolean) => void }) {
  const titleId = useId();
  const rankId = useId();
  const [range, setRange] = useState<ActivityRange>({ period: "week" });
  const [custom, setCustom] = useState(false);
  const [savedDates,setSavedDates]=useState<{from:string;to:string}|null>(null);
  const [showAll,setShowAll]=useState(false);
  const [seriesEnabled,setSeriesEnabled]=useState<SeriesVisibility>(allActivitySeriesVisible);
  const dateLauncher=useRef<HTMLButtonElement>(null);
  const closeDate=()=>{
    setCustom(false);
    dateLauncher.current?.focus({preventScroll:true});
  };
  const [pdf, setPdf] = useState<"idle" | "pending" | "error">("idle");
  const download = useRef<AbortController | null>(null);
  useEffect(() => () => { download.current?.abort(); }, []);
  const query = useInformationAnalyticsQuery(range, identity), s = query.data;
  // Server-confirmed presence of the optional ranking is authoritative for the administrative view.
  // Keep the existing History mounted across a pending range change, never across principal switches.
  useEffect(() => {
    if (query.isError || !system) onAuditAccess?.(false);
    else if (s) onAuditAccess?.(Array.isArray(s.mostVisits), !Array.isArray(s.mostVisits));
  }, [s, query.isError, system, onAuditAccess]);
  const canRank = system && Array.isArray(s?.mostVisits);
  const choose = (r: ActivityRange) => { download.current?.abort(); download.current = null; setPdf("idle"); setShowAll(false); setSeriesEnabled(allActivitySeriesVisible); setRange(r); setCustom(false); };
  const exportPdf = async () => {
    download.current?.abort();
    const ctrl = new AbortController(); download.current = ctrl; setPdf("pending");
    try {
      const selected=activitySeries.filter(item=>seriesEnabled[item.field]).map(item=>item.field);
      const file=selected.length===activitySeries.length
        ?await informationAnalyticsApi.pdf(range,ctrl.signal)
        :await informationAnalyticsApi.pdf(range,ctrl.signal,selected);
      if (ctrl.signal.aborted) return;
      if (!file.blob.size || !(file.contentType ?? file.blob.type).toLowerCase().startsWith("application/pdf")) throw new Error("Not PDF");
      const url = URL.createObjectURL(file.blob), link = document.createElement("a");
      link.href = url; link.download = "GF-App-Activity-" + (range.period === "custom" ? range.from + "_" + range.to : range.period) + ".pdf";
      try { document.body.append(link); link.click(); } finally { link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
      setPdf("idle");
    } catch { if (!ctrl.signal.aborted) setPdf("error"); }
  };
  const m = s?.metrics;
  const mods=totalScheduleModifications(m);
  const rank = system ? s?.mostVisits : undefined;
  const current = s ? compactRange(s.fromUtc ?? s.series[0]?.fromUtc ?? null,s.toUtc,s.timeZone) : null;
  const exactCurrent = s ? formatAnalyticsRange({...s,fromUtc:s.fromUtc??s.series[0]?.fromUtc??null}):null;
  const comparison=s?.comparison;
  const recent=range.period==="all";
  // A breakdown always describes the numerator of its card, not the lifetime/selected subtitle.
  const metricsForCards=comparison?.metrics ?? (recent?undefined:m);
  const adjusted=!!s&&!!comparison&&!recent&&(comparison.fromUtc!==s.fromUtc||comparison.toUtc!==s.toUtc);
  const comparisonRange=s&&comparison&&(recent||adjusted)
    ?compactRange(comparison.fromUtc,comparison.toUtc,s.timeZone,true):null;
  const previous=s&&comparison ? compactRange(comparison.previousFromUtc,comparison.previousToUtc,s.timeZone,true):null;
  const compareTitle={
    day:t("Compared with previous day"),week:t("Compared with previous week"),
    month:t("Compared with previous month"),year:t("Compared with previous year"),
    custom:t("Compared with previous period"),all:t("Recent trend · 30 days"),
  }[range.period];
  const recorded=!!comparison&&Object.values(comparison.quality).includes("recorded");
  const unavailable=!comparison||Object.values(comparison.changePercent).some(value=>value==null);
  const referenceDate=s?Date.parse(s.toUtc)-1:Date.now();
  const toDate=warsawActivityDate(referenceDate);
  const fromDate=s?.fromUtc?warsawActivityDate(Date.parse(s.fromUtc)):"";
  const selectedDates=savedDates??{from:validActivityRange(fromDate,toDate,warsawActivityDate())?fromDate:"",to:toDate};
  const cards: [ChartField, string, ReactNode, string][] = [
    ["visits", t("Recorded visits"), <GroupIcon size={28} />, "teal"],
    ["medianSeconds", t("Median session"), <ClockIcon size={28} />, "violet"],
    ["swaps", t("Swap actions"), <SwapOffersIcon size={28} />, "teal"],
    ["corrections", t("Correction actions"), <PencilIcon size={26} />, "amber"],
  ];
  return <section className={styles.panel} aria-labelledby={titleId}><header className={styles.header}>
    <div className={styles.heading}><span className={styles.headingIcon}><ActivityIcon name="chart"/></span><h2 id={titleId}>{t("App activity")}</h2></div>
    <div className={styles.headerControls}>
      <button className={styles.toolButton+" "+styles.dateButton} type="button" ref={dateLauncher} aria-haspopup="dialog" aria-expanded={custom} aria-pressed={range.period==="custom"}
        aria-label={t("Date range")} title={[exactCurrent,s?.timeZone].filter(Boolean).join(" · ") || undefined} onClick={()=>setCustom(true)}>
        <ActivityIcon name="date"/><span>{current??t("Date range")}</span><svg className={styles.chevron} width="12" height="12" viewBox="0 0 16 16" aria-hidden="true"><path d="m3 6 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.5"/></svg>
      </button>
      <div className={styles.periods} role="group" aria-label={t("Activity period")}>{presets.map(([period,label])=>
        <button key={period} type="button" aria-pressed={range.period===period} onClick={()=>choose({period})}>{label()}</button>)}</div>
      <button className={styles.export} type="button" disabled={!s || pdf==="pending"} onClick={()=>void exportPdf()}>
        <ActivityIcon name="pdf"/>{pdf==="pending"?t("Preparing PDF…"):t("Export PDF")}</button>
    </div></header>
    {custom&&<ActivityDateRangeDialog initialFrom={selectedDates.from} initialTo={selectedDates.to} onClose={closeDate}
      onApply={(from,to)=>{setSavedDates({from,to});choose({period:"custom",from,to});dateLauncher.current?.focus({preventScroll:true});}}/>}
    {pdf === "error" && <p role="alert" className={styles.empty}>{t("Could not export PDF. Please try again.")}</p>}
    {query.isLoading ? <p role="status" className={styles.empty}>{t("Loading activity summary...")}</p> : !s || !m || query.isError ?
      <div role="alert" className={styles.empty}>{t("Could not load activity summary.")} <button type="button" onClick={() => void query.refresh()}>{t("Retry")}</button></div> : <>
        <div className={styles.dashboard}>
          <div className={styles.primary}>
            <div className={styles.highlights}>
              <section className={styles.highlight}>
                <h3>{t("Total active time")}</h3>
                <div className={styles.activeRow}>
                  <div className={styles.big} data-missing={m.totalSeconds==null}>{duration(m.totalSeconds)}</div>
                  {!recent&&<Delta value={s.changePercent.totalSeconds} quality={comparison?.quality.totalSeconds}/>}
                </div>
                <p className={styles.meta}>{t("Measured across {0} sessions",display(m.measuredSessions))}</p>
              </section>
              <section className={styles.highlight+" "+styles.modifications}>
                <span className={styles.scheduleIcon}><ActivityIcon name="schedule"/></span>
                <div className={styles.modBody}>
                  <h3>{t("Schedule modifications")}</h3>
                  <div className={styles.modSummary}>
                    <div className={styles.modTotal}>
                      <div className={styles.big} data-missing={mods==null}>{display(mods)}</div>
                      {!recent&&<Delta value={s.changePercent.scheduleModifications} quality={comparison?.quality.scheduleModifications}/>}
                    </div>
                    <div className={styles.modBreakdown}>
                      <div className={styles.bar} data-empty={!mods} data-split={!!mods && !!m.automaticModifications && !!m.manualModifications} aria-hidden="true"><i style={{width:mods && m.automaticModifications!=null?100*m.automaticModifications/mods+"%":"0%"}}/></div>
                      <div className={styles.barLegend}>
                        <span>{t("Automatic modifications label")} <b>{display(m.automaticModifications)}</b>
                          {!recent&&<Delta compact value={s.changePercent.automaticModifications} quality={comparison?.quality.automaticModifications}/>}
                        </span>
                        <span>{t("Manual")} <b>{display(m.manualModifications)}</b>
                          {!recent&&<Delta compact value={s.changePercent.manualModifications} quality={comparison?.quality.manualModifications}/>}
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
              </section>
            </div>
            <ActivityChart key={[range.period,range.from,range.to].join(":")} summary={s} enabled={seriesEnabled}
              onToggle={field=>setSeriesEnabled(current=>({...current,[field]:!current[field]}))}/>
          </div>
          <aside className={styles.comparison}>
            <h3>{previous||recent?compareTitle:t("Period comparison")}</h3>
            {comparisonRange&&previous ? <p className={styles.comparisonDates}>
              <span>{recent?t("Last 30 completed days"):t("Comparable current window")}: {comparisonRange}</span>
              <span>{recent?t("Previous 30 days"):t("Equivalent previous window")}: {previous}</span>
            </p>:<p>{previous??t("No comparable previous period.")}</p>}
            <div className={styles.metricList}>{cards.map(([key,label,icon,tone])=>{
              const format=(value:number|null|undefined)=>key==="medianSeconds"?duration(value??null):display(value);
              const active=metricsForCards?.[key];
              return <Metric key={key} icon={icon} label={label} value={format(active)}
                subtitle={recent?t("All time: {0}",format(m[key])):adjusted?t("Selected period: {0}",format(m[key])):undefined} delta={comparison?.changePercent[key]}
                quality={comparison?.quality[key]} tone={tone}
                breakdown={key==="swaps"||key==="corrections"?<ActionBreakdown kind={key} metrics={metricsForCards}/>:undefined}/>;
            })}</div>
            {recent&&comparison&&<div className={styles.recentTime}>
              <span>{t("Recent active time")}: <strong>{duration(comparison.metrics.totalSeconds)}</strong></span>
              <Delta value={comparison.changePercent.totalSeconds} quality={comparison.quality.totalSeconds}/>
            </div>}
            {(recent||adjusted)&&comparison&&<div className={styles.recentTime}>
              <span>{recent?t("Recent schedule modifications"):t("Comparable schedule modifications")}: <strong>{display(totalScheduleModifications(comparison.metrics))}</strong></span>
              <Delta value={comparison.changePercent.scheduleModifications} quality={comparison.quality.scheduleModifications}/>
            </div>}
            {(recorded||unavailable)&&<p className={styles.comparisonNotes}>
              {recorded&&<span>{t("Some changes are based on recorded data only.")}</span>}
              {unavailable&&<span>{t("A comparison needs comparable data and a non-zero previous value.")}</span>}
            </p>}
          </aside>
        </div>
        <div className={styles.lower} data-ranking={canRank}>
          <section className={styles.bottomCard}>
            <h3>{t("Session range")}</h3>
            <dl className={styles.sessionRange}>
              <div><ClockIcon size={29}/><div><dt>{t("Shortest session")}</dt><dd>{duration(m.minSeconds)}</dd></div></div>
              <div><ClockIcon size={29}/><div><dt>{t("Longest session")}</dt><dd>{duration(m.maxSeconds)}</dd></div></div>
            </dl>
          </section>
          <section className={styles.bottomCard} aria-label={canRank?t("Most visits"):t("Measured sessions")}>
            {canRank ? <>
              <div className={styles.rankHeader}>
                <h3>{t("Most visits")}</h3>
                {!!rank&&rank.length>3&&<button type="button" className={styles.secondary} aria-expanded={showAll} aria-controls={rankId} onClick={()=>setShowAll(!showAll)}>
                  {showAll?t("Show less"):t("Show all people")}
                  <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true"><path d={showAll?"m3 10 5-5 5 5":"M3 8h10m-4-4 4 4-4 4"} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></svg>
                </button>}
              </div>
              {rank?.length ? <ol id={rankId} className={styles.ranking} role="list">
                {(showAll?rank:rank.slice(0,3)).map((person,index)=>
                  <li key={index} data-position={Math.min(index+1,4)}>
                    <div className={styles.rankPosition}>#{index+1}</div>
                    <div className={styles.rankPerson}>
                      <span className={styles.initials} aria-hidden="true">{initials(person.name)}</span>
                      <span className={styles.personName} title={person.name}>{person.name}</span>
                      <span className={styles.rankCount}><strong>{display(person.visits)}</strong><small>{t("Visits")}</small></span>
                    </div>
                  </li>)}
              </ol> : <small>{t("No recorded visits in this period.")}</small>}
            </> :
              <><h3>{t("Measured sessions")}</h3><div className={styles.sessionCount}><GroupIcon size={28}/><strong>{display(m.measuredSessions)}</strong></div></>}
          </section>
        </div>
        <ActivityDataTable summary={s}/>
        <footer className={styles.coverage}>
          <span>{t("Active time counts measured foreground use, not working hours.")}</span>
          {m.measuredSessions===0 && <span>{t("No measured sessions in this period.")}</span>}
          {s.coverage.isPartial && <span>{t("Recording covers only part of this period.")}</span>}
          {(s.coverage.visitsFromUtc||s.coverage.sessionsFromUtc||s.coverage.modificationsFromUtc)&&
            <details><summary>{t("Recording coverage")}</summary><div>
              {s.coverage.visitsFromUtc && <span>{t("Visits recorded since {0}.",formatAnalyticsDate(s.coverage.visitsFromUtc,s.timeZone))}</span>}
              {s.coverage.sessionsFromUtc && <span>{t("Sessions measured since {0}.",formatAnalyticsDate(s.coverage.sessionsFromUtc,s.timeZone))}</span>}
              {s.coverage.modificationsFromUtc && <span>{t("Modifications recorded since {0}.",formatAnalyticsDate(s.coverage.modificationsFromUtc,s.timeZone))}</span>}
            </div></details>}
        </footer>
      </>}
  </section>;
}
