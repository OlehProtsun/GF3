import { getLocale, t } from "@shared/i18n";
import { formatMedianSession, type ChartField } from "../model/informationAnalytics";

type Series = { field: ChartField; label: () => string; color: string; dash?: string };
export const activitySeries: readonly Series[] = [
  { field:"visits", label:()=>t("Visits"), color:"#8500fa" },
  { field:"medianSeconds", label:()=>t("Median session"), color:"#248dff", dash:"5 3" },
  { field:"swaps", label:()=>t("Swaps"), color:"#00a88f" },
  { field:"corrections", label:()=>t("Corrections"), color:"#f39100", dash:"4 3" },
];

export type SeriesVisibility=Record<ChartField,boolean>;
export const allActivitySeriesVisible:SeriesVisibility={visits:true,medianSeconds:true,swaps:true,corrections:true};

export function displaySeriesValue(field: ChartField, value: number | null) {
  if(value==null) return t("Not available");
  return field==="medianSeconds" ? formatMedianSession(value) : value.toLocaleString(getLocale());
}
