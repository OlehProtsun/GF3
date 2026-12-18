import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { getLocale, t } from "@shared/i18n";
import {
  areActivityBucketsHourly, formatAnalyticsBucket, formatAnalyticsBucketDetail, formatAnalyticsDate, getVisitsChartScale,
  type ActivityBucket, type ChartField, type InformationAnalyticsSummary
} from "../model/informationAnalytics";
import styles from "./InformationAnalytics.module.css";

import { displaySeriesValue as display, activitySeries as lines, type SeriesVisibility } from "./activitySeries";

const x = (n: number, i: number) => n === 1 ? 300 : 16 + 568 * i / (n - 1);
const y = (v: number, max: number) => 117 - 110 * v / max;
type Coord = [x:number,y:number];
// Monotone cubic interpolation, split out independently for each measured run.
// Weighted tangents flatten at direction changes, so curves do not invent peaks or negative values.
function smooth(points:Coord[]) {
  const edge=(i:number)=>(points[i+1][1]-points[i][1])/(points[i+1][0]-points[i][0]);
  if(points.length===1)return `M${points[0][0]} ${points[0][1]}`;
  const tangent=points.map((_,i)=>{
    const a=i===0?edge(0):edge(i-1), b=i===points.length-1?a:edge(i);
    return a*b>0 ? 2*a*b/(a+b):0;
  });
  return points.map(([bx,by],i)=>{
    if(!i)return `M${bx} ${by}`;
    const [ax,ay]=points[i-1],th=(bx-ax)/3;
    return `C${ax+th} ${ay+tangent[i-1]*th} ${bx-th} ${by-tangent[i]*th} ${bx} ${by}`;
  }).join(" ");
}
function measuredRuns(series:ActivityBucket[], field:ChartField, yFor:(v:number)=>number) {
  const runs:Coord[][]=[];
  let run:Coord[]=[];
  series.forEach((point,i)=>{
    const value=point[field];
    if(value==null) {run=[];return;}
    if(!run.length) runs.push(run);
    run.push([x(series.length,i),yFor(value)]);
  });
  return runs;
}
type Point = { i: number; source: "keyboard" | "touch" | "pointer" };
export function ActivityChart({ summary, enabled, onToggle }: {
  summary:InformationAnalyticsSummary; enabled:SeriesVisibility; onToggle:(field:ChartField)=>void;
}) {
  const { series, period, timeZone } = summary;
  const [active, setActive] = useState<Point | null>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const pointer = useRef("");
  const id = useId();
  const visible = lines.filter(l => enabled[l.field]);
  const counts = getVisitsChartScale(series.flatMap(b => visible.filter(l => l.field !== "medianSeconds").map(l => ({ visits: b[l.field] }))));
  const mins = getVisitsChartScale(series.map(b => ({ visits: b.medianSeconds == null ? null : b.medianSeconds / 60 })));
  const coord = (f: ChartField, v: number) => f === "medianSeconds" ? y(v / 60, mins.max) : y(v, counts.max);
  const n = series.length;
  const b = active ? series[active.i] : undefined;
  const labelPeriod = areActivityBucketsHourly(summary) ? "day" : period;
  const detail = b ? formatAnalyticsBucketDetail(b, labelPeriod, timeZone) : null;
  const endDate = (b: ActivityBucket) => period === "custom" && Date.parse(b.toUtc) - Date.parse(b.fromUtc) > 25 * 3600000 ?
    formatAnalyticsDate(new Date(Date.parse(b.toUtc) - 1).toISOString(), timeZone) : null;
  const explore = (clientX: number, source: Point["source"]) => {
    const rect = canvas.current?.getBoundingClientRect();
    if (!rect || !n) return;
    const rel = rect.width > 0 ? ((clientX - rect.left) / rect.width * 600 - 16) / 568 : 0;
    setActive({ i: Math.max(0, Math.min(n - 1, Math.round(rel * (n - 1)))), source });
  };
  const keys = (e: KeyboardEvent) => {
    if (!n) return;
    if (e.key === "Escape") { e.preventDefault(); setActive(null); return; }
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const i = e.key === "Home" ? 0 : e.key === "End" ? n - 1 : active
      ? Math.min(n - 1, Math.max(0, active.i + (e.key === "ArrowRight" ? 1 : -1))) : e.key === "ArrowRight" ? 0 : n - 1;
    setActive({ i, source: "keyboard" });
  };
  const touch = active?.source === "touch";
  useEffect(() => {
    if (!touch) return;
    const dismiss = (e: PointerEvent) => { if (!canvas.current?.contains(e.target as Node)) setActive(null); };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [touch]);
  const tickIndexes = new Set(Array.from({ length: Math.min(7, n) }, (_, i) => Math.round(i * (n - 1) / Math.max(1, Math.min(7, n) - 1))));
  const rangeLabel = (b: ActivityBucket) => {
    const d = formatAnalyticsBucketDetail(b, labelPeriod, timeZone);
    return [d.date, d.time, endDate(b)].filter(Boolean).join(" · ");
  };
  return <section className={styles.chart} aria-labelledby={id}>
    <div className={styles.chartHeader}>
      <h3 id={id}>{t("Activity trends")}</h3>
      <div className={styles.legend} role="group" aria-label={t("Visible series")}>
        {lines.map(line => (
          <label key={line.field} data-checked={enabled[line.field]} style={{"--tone":line.color} as CSSProperties}>
            <input type="checkbox" checked={enabled[line.field]}
              onChange={()=>onToggle(line.field)}/>
            <svg className={styles.seriesPreview} width="25" height="9" viewBox="0 0 25 9" aria-hidden="true">
              <path d="M2 4.5h21" stroke={line.color} strokeWidth="2" strokeDasharray={line.dash} strokeLinecap="round"/>
            </svg>
            <span>{line.label()}</span>
          </label>
        ))}
      </div>
    </div>
    {!visible.length ? <p className={styles.empty}>{t("Select a series to view the chart.")}</p> : !n ? <p className={styles.empty}>{t("No chart data in this period.")}</p> : <>
      <div className={styles.axisTitles}><span>{t("Events")}</span><span>{t("Minutes")}</span></div>
      <div className={styles.plotShell}>
        <div className={styles.plotYAxis} aria-hidden="true">{counts.ticks.map(v => <span key={v}>{v.toLocaleString(getLocale())}</span>)}</div>
        <div className={styles.plot}><div ref={canvas} className={styles.plotCanvas} role="group" tabIndex={0}
          aria-label={t("Activity trends")} aria-describedby={id + "-help"} onFocus={() => setActive(a => a ?? { i: 0, source: "keyboard" })}
          onBlur={() => setActive(null)} onKeyDown={keys}
          onPointerMove={e => { if (e.pointerType !== "touch") explore(e.clientX, "pointer"); }}
          onPointerLeave={() => setActive(a => a?.source === "pointer" ? null : a)}
          onPointerDown={e => { pointer.current = e.pointerType; }} onClick={e => { if (e.detail) explore(e.clientX, pointer.current === "touch" ? "touch" : "pointer"); }}>
          <span className={styles.srOnly} id={id + "-help"}>{t("Use Left and Right to explore the chart. Press Escape to close the point details.")}</span>
          <svg className={styles.graph} viewBox="0 0 600 124" preserveAspectRatio="none" aria-hidden="true">
            <defs><linearGradient id={id+"-visit-area"} x1="0" x2="0" y1="0" y2="1" gradientUnits="objectBoundingBox">
              <stop stopColor="#9412ef" stopOpacity=".14"/><stop offset="1" stopColor="#9412ef" stopOpacity="0"/>
            </linearGradient></defs>
            {counts.ticks.map(v=><line key={v} x1={0} x2={600} y1={y(v,counts.max)} y2={y(v,counts.max)} className={styles.gridLine} vectorEffect="non-scaling-stroke"/>)}
            <path d="M0 7 V117 H600 V7" className={styles.axisLine} vectorEffect="non-scaling-stroke"/>
            {visible.map(({field,color,dash})=>{
              const runs=measuredRuns(series,field,v=>coord(field,v));
              return <g key={field} data-series={field}>
                {field==="visits"&&runs.map((run,i)=>run.length>1&&<path key={i} d={smooth(run)+` L${run.at(-1)![0]} 117 H${run[0][0]} Z`}
                  fill={`url(#${id}-visit-area)`}/>)}
                <path d={runs.map(smooth).join(" ")} fill="none" stroke={color} strokeWidth={1.8}
                  strokeDasharray={dash} strokeLinecap="round" vectorEffect="non-scaling-stroke"/>
              </g>;
            })}
            {b&&active&&<line className={styles.guide} x1={x(n,active.i)} x2={x(n,active.i)} y1={7} y2={117} vectorEffect="non-scaling-stroke"/>}
          </svg>
          {visible.flatMap(({field,color})=>series.map((p,i)=>{
            const value=p[field];
            if(value==null||(i!==active?.i&&(series[i-1]?.[field]!=null||series[i+1]?.[field]!=null)))return null;
            return <span key={field+p.fromUtc} aria-hidden="true" className={styles.point} data-active={i===active?.i}
              style={{left:x(n,i)/6+"%",top:coord(field,value)/1.24+"%","--tone":color} as CSSProperties}/>;
          }))}
          {b && detail && active && <div role="tooltip" className={styles.tooltip} data-side={x(n, active.i) > 300 ? "left" : "right"}
            style={{ "--point-x": x(n, active.i) / 6 + "%" } as CSSProperties}>
            <time dateTime={b.fromUtc} title={rangeLabel(b)}>{labelPeriod==="week"
              ? new Intl.DateTimeFormat(getLocale(),{weekday:"short",day:"numeric",month:"short",timeZone}).format(new Date(b.fromUtc))
              : rangeLabel(b)}</time>
            {visible.map(l => <span className={styles.tooltipValue} key={l.field}><span><i style={{background:l.color}} aria-hidden="true"/>{l.label()}</span><strong>{display(l.field, b[l.field])}</strong></span>)}
          </div>}
          <span className={styles.srOnly} aria-live="polite">{b && active?.source === "keyboard" ? [rangeLabel(b), ...visible.map(l => l.label() + ": " + display(l.field, b[l.field]))].join(". ") : ""}</span>
        </div><div className={styles.plotXAxis} aria-hidden="true">{Array.from(tickIndexes).map(i => <span key={i} data-intermediate={i !== 0 && i !== n - 1}
          style={{ left: x(n, i) / 6 + "%" }}>{formatAnalyticsBucket(series[i], labelPeriod, timeZone)}</span>)}</div></div>
        <div className={styles.plotYAxis} aria-hidden="true">{mins.ticks.map(v => <span key={v}>{v.toLocaleString(getLocale())}</span>)}</div>
      </div>
    </>}
  </section>;
}
