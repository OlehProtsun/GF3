namespace WebApi.Services;

public sealed partial class AppActivitySummaryService
{
    private const string EligibleVisit = $"action IN ({WorkflowAnalyticsService.Visits}) AND actor_role IN ('employee','manager')";

    // The singleton is seeded by migration; unlike legacy action-log defaults, both visit and
    // foreground writers require its actual presence. Its absence cannot establish complete coverage.
    private const string CoverageSql = $"""
        SELECT
          (SELECT MIN(occurred_at_utc) FROM workflow_log_entry WHERE {EligibleVisit} AND occurred_at_utc < @now) AS VisitsFrom,
          CASE WHEN @all = 1 THEN (SELECT MIN(occurred_at_utc) FROM workflow_log_entry WHERE
           (({WorkflowAnalyticsService.SwapActionPredicate}) OR ({WorkflowAnalyticsService.CorrectionActionPredicate}))
           AND occurred_at_utc < @now) END AS ActionsFrom,
          (SELECT MIN(started_unix) FROM foreground_activity_session WHERE started_unix < @endSecond) AS SessionsFrom,
          (SELECT started_unix FROM schedule_modification_coverage WHERE id = 1 AND started_unix < @endSecond) AS ModStart,
          CASE WHEN @all = 1 THEN (SELECT MIN(occurred_unix) FROM schedule_modification_event WHERE occurred_unix < @endSecond) END AS FirstMod,
          (SELECT workflow_complete_from_unix FROM schedule_modification_coverage WHERE id = 1
           AND workflow_complete_from_unix < @endSecond) AS CompleteFrom,
          EXISTS (SELECT 1 FROM workflow_log_settings WHERE id = 1 AND is_enabled = 1 AND audience = 'all') AS FullPolicy
        """;

    // One bound JSON parameter for <= 96 display intervals plus current/previous totals; indexed
    // ranges for each interval rather than one query per displayed point or loading raw events.
    private const string WindowsSql = """
        SELECT json_extract(value,'$.I') AS i, json_extract(value,'$.S') AS s,
               json_extract(value,'$.E') AS e, json_extract(value,'$.U') AS u,
               json_extract(value,'$.V') AS v FROM json_each(@bounds)
        """;
    // Recorded decisions, not unique requests. A manager can execute a contract-reviewed employee
    // publication or acceptance; the contract approval notification does not count again. A manager
    // cancelling from the container, history deletion, overdue expiry and open manual shifts are
    // not decisions by either of the two swap participants.
    private const string CountsSql = $"""
        WITH b AS ({WindowsSql})
        SELECT b.i AS I, SUM(CASE WHEN {EligibleVisit} THEN 1 ELSE 0 END) AS Visits,
            SUM(CASE WHEN {WorkflowAnalyticsService.SwapActionPredicate} THEN 1 ELSE 0 END) AS Swaps,
            SUM(CASE WHEN {WorkflowAnalyticsService.CorrectionActionPredicate} THEN 1 ELSE 0 END) AS Corrections,
            COUNT(*) FILTER (WHERE b.i < 0 AND actor_role IN ('employee','manager') AND
                action LIKE 'Published a shift swap from schedule %') AS SwapPublished,
            COUNT(*) FILTER (WHERE b.i < 0 AND actor_role IN ('employee','manager') AND
                (action LIKE 'Accepted exchange #%' OR (action LIKE 'Accepted %''s shift from schedule %'
                    AND action NOT LIKE 'Accepted an open shift from schedule %'))) AS SwapAccepted,
            COUNT(*) FILTER (WHERE b.i < 0 AND ((actor_role = 'employee' AND action LIKE 'Rejected private shift swap #%')
                OR ({WorkflowAnalyticsService.OwnerWithdrawal}))) AS SwapRejectedOrCancelled,
            COUNT(*) FILTER (WHERE b.i < 0 AND actor_role = 'manager' AND
                action LIKE 'Approved %''s shift correction in schedule %') AS CorrectionAccepted,
            COUNT(*) FILTER (WHERE b.i < 0 AND ((actor_role = 'manager' AND action LIKE 'Rejected %''s shift correction in schedule %')
                OR (actor_role = 'employee' AND action LIKE 'Cancelled shift correction #% in schedule %'))) AS CorrectionRejectedOrCancelled
        FROM b CROSS JOIN workflow_log_entry w ON w.occurred_at_utc >= b.s AND w.occurred_at_utc < b.e
        GROUP BY b.i
        """;
    private const string DurationsSql = $"""
        WITH b AS ({WindowsSql}), measured AS (
          SELECT b.i, f.last_unix - f.started_unix AS seconds
          FROM b CROSS JOIN foreground_activity_session f ON f.started_unix >= b.u AND f.started_unix < b.v
          WHERE f.last_unix > f.started_unix AND f.last_unix <= @nowSecond
            AND (f.is_closed = 1 OR f.last_unix < @stale)
        ), ordered AS (
          SELECT i, seconds, ROW_NUMBER() OVER (PARTITION BY i ORDER BY seconds) AS r,
                 COUNT(*) OVER (PARTITION BY i) AS n FROM measured
        )
        SELECT i AS I, COUNT(*) AS N, SUM(seconds) AS Total, MIN(seconds) AS Min, MAX(seconds) AS Max,
          AVG(CASE WHEN r IN ((n+1)/2, (n+2)/2) THEN seconds END) AS Median FROM ordered GROUP BY i
        """;
    // Only the report, prior and (when distinct) comparison totals need modification counts.
    // Reuse the same half-open UTC windows and the occurred_unix index, not operation IDs/log text.
    private const string ModificationCountsSql = $"""
        WITH b AS ({WindowsSql})
        SELECT b.i AS I, SUM(m.automatic_count) AS Automatic, SUM(m.manual_count) AS Manual
        FROM b CROSS JOIN schedule_modification_event m ON m.occurred_unix >= b.u AND m.occurred_unix < b.v
        WHERE b.i < 0
        GROUP BY b.i
        """;

    // Called only for a verified SystemManager UI request, never for a regular manager or PDF.
    private const string RankingSql = $"""
        WITH v AS (
          SELECT id, occurred_at_utc, actor_name, actor_role || ':' ||
             CASE WHEN COALESCE(actor_employee_id, actor_manager_id) IS NULL THEN 'legacy:' || lower(trim(actor_name))
             ELSE CAST(COALESCE(actor_employee_id, actor_manager_id) AS TEXT) END AS k
          FROM workflow_log_entry WHERE {EligibleVisit} AND occurred_at_utc >= @start AND occurred_at_utc < @end
        ), ranked AS (
          SELECT k, actor_name, COUNT(*) OVER (PARTITION BY k) AS N,
            ROW_NUMBER() OVER (PARTITION BY k ORDER BY occurred_at_utc DESC, id DESC) AS r FROM v
        )
        SELECT actor_name AS Name, N AS Visits FROM ranked WHERE r = 1
        ORDER BY N DESC, actor_name COLLATE NOCASE, k
        """;
}
