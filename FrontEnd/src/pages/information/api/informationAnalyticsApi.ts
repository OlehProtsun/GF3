import { useEffect, useMemo } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getAuthGeneration, request, requestFile } from "@shared/api/httpClient";
import { getLanguage } from "@shared/i18n";
import { queryKeys } from "@shared/api/queryKeys";
import type { ActivityRange, ChartField, InformationAnalyticsSummary } from "../model/informationAnalytics";

function queryFor(range: ActivityRange) {
  return range.period === "custom" ? { period: range.period, from: range.from, to: range.to } : { period: range.period };
}
export const informationAnalyticsApi = {
  async read(range: ActivityRange, signal?: AbortSignal) {
    const data = await request<InformationAnalyticsSummary>("app-activity/summary", { query: queryFor(range), signal });
    if (data?.period !== range.period || !data.metrics || !data.changePercent || !data.coverage || !Array.isArray(data.series))
      throw new Error("Invalid activity summary.");
    return data;
  },
  async pdf(range: ActivityRange, signal?: AbortSignal, series?: readonly ChartField[]) {
    return requestFile("app-activity/export/pdf", {
      query: { ...queryFor(range), locale: getLanguage(), ...(series&&{series:series.length?series.join(","):"none"}) },
      signal,
    });
  },
};
export function useInformationAnalyticsQuery(range: ActivityRange, identity: string) {
  // Include role, principal and auth generation. Never show an earlier role's data while switching.
  const client = useQueryClient();
  const gen = getAuthGeneration();
  const key = useMemo(() => [...queryKeys.workflowLogs.analyticsAll, gen, identity, range.period, range.from ?? "", range.to ?? ""],
    [gen, identity, range.period, range.from, range.to]);
  const query = useQuery<InformationAnalyticsSummary>({
    queryKey: key, queryFn: ({ signal }) => informationAnalyticsApi.read(range, signal), staleTime: 30_000,
  });
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") client.invalidateQueries({ queryKey: key, exact: true });
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [client, key]);
  return { ...query, refresh: () => client.invalidateQueries({ queryKey: key, exact: true }) };
}
