import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "@shared/api/httpClient";
import { queryKeys } from "@shared/api/queryKeys";
import type { AnalyticsPeriod, InformationAnalyticsSummary } from "../model/informationAnalytics";

export const informationAnalyticsApi = {
  async read(period: AnalyticsPeriod, signal?: AbortSignal) {
    const summary = await request<InformationAnalyticsSummary>("workflow-logs/analytics", { query: { period }, signal });
    if (summary?.period !== period || !summary.sessions || !summary.workflowCounts ||
      !Array.isArray(summary.people) || !Array.isArray(summary.visitsSeries)) throw new Error("Invalid activity summary.");
    return summary;
  },
};

export function useInformationAnalyticsQuery(period: AnalyticsPeriod) {
  const client = useQueryClient();
  const refresh = () => client.invalidateQueries({ queryKey: queryKeys.workflowLogs.analytics(period), exact: true });
  const query = useQuery<InformationAnalyticsSummary>({
    queryKey: queryKeys.workflowLogs.analytics(period),
    queryFn: ({ signal }) => informationAnalyticsApi.read(period, signal),
    staleTime: 30_000,
  });
  // Session estimates can change without another workflow log. Only refresh a visible Information page.
  useEffect(() => {
    const interval = window.setInterval(() => {
      if (document.visibilityState === "visible")
        void client.invalidateQueries({ queryKey: queryKeys.workflowLogs.analytics(period), exact: true });
    }, 60_000);
    return () => window.clearInterval(interval);
  }, [client, period]);
  return { ...query, refresh };
}
