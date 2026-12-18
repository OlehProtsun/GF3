import { useId, type CSSProperties } from "react";
import { getLocale, t } from "@shared/i18n";
import {
  areActivityBucketsHourly, formatActivityTableInterval, formatAnalyticsDate, formatAnalyticsRange,
  type InformationAnalyticsSummary,
} from "../model/informationAnalytics";
import { activitySeries, displaySeriesValue } from "./activitySeries";
import styles from "./InformationAnalytics.module.css";

export function ActivityDataTable({summary}: {summary:InformationAnalyticsSummary}) {
  const id=useId();
  const {series,timeZone}=summary;
  if(!series.length)return null;
  const hourly=areActivityBucketsHourly(summary);
  const from=summary.fromUtc??series[0].fromUtc;
  const context=hourly?formatAnalyticsDate(from,timeZone):formatAnalyticsRange({...summary,fromUtc:from});
  const count=series.length.toLocaleString(getLocale());
  return <details className={styles.chartData}>
    <summary className={styles.tableSummary}>
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="m3 6 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/></svg>
      <span className={styles.tableTitle} id={id}>{t("Chart data")}</span>
      <span className={styles.tableContext}>{context ? context+" · " : ""}{timeZone}</span>
      <span className={styles.intervalCount}>{t("Intervals")}: {count}</span>
    </summary>
    <div className={styles.tableScroll} role="region" tabIndex={0} aria-label={t("Chart intervals")}>
      <table aria-labelledby={id}>
        <colgroup><col className={styles.intervalColumn}/><col/><col className={styles.medianColumn}/><col/><col/></colgroup>
        <thead><tr>
          <th scope="col">{hourly?t("Time"):t("Interval")}</th>
          {activitySeries.map(line=><th key={line.field} scope="col">
            <span className={styles.columnHeading}><i aria-hidden="true" style={{"--tone":line.color} as CSSProperties}/>{line.label()}</span>
          </th>)}
        </tr></thead>
        <tbody>
          {series.map(point=><tr key={point.fromUtc}>
            <th scope="row"><time dateTime={point.fromUtc}>{formatActivityTableInterval(point,timeZone,hourly)}</time></th>
            {activitySeries.map(line=><td key={line.field}>{displaySeriesValue(line.field,point[line.field])}</td>)}
          </tr>)}
        </tbody>
      </table>
    </div>
    {series.length>6&&<p className={styles.tableHint}>
      <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path d="m3 6 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/></svg>
      {t("Scroll to see all intervals")}
    </p>}
  </details>;
}
