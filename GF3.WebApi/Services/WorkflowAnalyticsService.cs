using System.Globalization;
using System.Security.Claims;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using WebApi.Auth;
using WebApi.Contracts.WorkflowLogs;
using WebApi.Realtime;

namespace WebApi.Services;

public sealed class WorkflowAnalyticsService(
    AppDbContext db, TimeProvider clock, IWorkflowLogService workflowLogs, IRealtimeNotifier realtime)
{
    // One foreground signal every ~30 s. Longer gaps are not extrapolated into activity.
    internal const int MaximumGapSeconds = 45;
    private const int MinimumPulseSpacingSeconds = 10;
    private const int NearDuplicateVisitSeconds = 5;
    internal const string Visits = "'Opened platform', 'Opened platform via PWA', 'Opened platform via browser'";
    private const string TimeZone = "Europe/Warsaw";
    private static readonly TimeZoneInfo Warsaw = TimeZoneInfo.FindSystemTimeZoneById(TimeZone);

    public async Task RecordVisitAsync(ClaimsPrincipal? user, string? launchMode, CancellationToken ct)
    {
        if (GetActor(user) is not { } actor) return;
        var now = clock.GetUtcNow().ToUniversalTime();
        var since = now.AddSeconds(-NearDuplicateVisitSeconds);
        int? employeeId = actor.Role == AuthRoles.Employee ? actor.Id : null;
        int? managerId = actor.Role == AuthRoles.Manager ? actor.Id : null;
        var mode = launchMode is "pwa" or "browser" ? launchMode : null;

        var written = await db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO workflow_log_entry (occurred_at_utc, actor_role, actor_employee_id, actor_manager_id, actor_name, action, launch_mode)
            SELECT {now}, {actor.Role}, {employeeId}, {managerId}, {actor.Name}, 'Opened platform', {mode}
            WHERE EXISTS (SELECT 1 FROM workflow_log_settings
                          WHERE id = 1 AND is_enabled = 1 AND audience IN ('all', {actor.Audience}))
              AND NOT EXISTS (
                 SELECT 1 FROM workflow_log_entry
                 WHERE action = 'Opened platform' AND occurred_at_utc >= {since} AND occurred_at_utc <= {now}
                   AND actor_role = {actor.Role} AND COALESCE(actor_employee_id, actor_manager_id) = {actor.Id}
              )
            """, ct);

        if (written != 0)
            await realtime.NotifyManagerDataChangedAsync("workflow-logs", null, "workflow-visit-recorded");
    }

    public Task<int> RecordForegroundAsync(ClaimsPrincipal? user, CancellationToken ct)
    {
        if (GetActor(user) is not { } actor) return Task.FromResult(0);
        var now = clock.GetUtcNow().ToUnixTimeSeconds();
        var cutoff = now - MaximumGapSeconds;

        // A single SQLite statement atomically merges all tabs and reconnects for this account.
        // Persist only the first/last server observation, never device ids, URLs, or individual pulses.
        return db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO foreground_activity_session (actor_role, actor_id, started_unix, last_unix, is_closed)
            SELECT {actor.Role}, {actor.Id},
                   COALESCE((
                     SELECT started_unix FROM foreground_activity_session
                     WHERE actor_role = {actor.Role} AND actor_id = {actor.Id} AND is_closed = 0
                       AND started_unix <= {now} AND last_unix >= {cutoff}
                     ORDER BY started_unix DESC LIMIT 1
                   ), {now}), {now}, 0
            WHERE EXISTS (SELECT 1 FROM workflow_log_settings
                          WHERE id = 1 AND is_enabled = 1 AND audience IN ('all', {actor.Audience}))
            ON CONFLICT (actor_role, actor_id, started_unix) DO UPDATE SET last_unix = excluded.last_unix
            WHERE foreground_activity_session.is_closed = 0
              AND excluded.last_unix >= foreground_activity_session.last_unix + {MinimumPulseSpacingSeconds}
            """, ct);
    }

    private sealed record Actor(string Role, string Audience, int Id, string Name);

    private static Actor? GetActor(ClaimsPrincipal? user)
    {
        if (user?.Identity?.IsAuthenticated != true) return null;
        var role = user.FindFirstValue(ClaimTypes.Role);
        var identifierClaim = role switch
        {
            AuthRoles.Employee => "employee_id",
            AuthRoles.Manager => "manager_id",
            _ => null,
        };
        if (identifierClaim is null ||
            !int.TryParse(user.FindFirstValue(identifierClaim), NumberStyles.None, CultureInfo.InvariantCulture, out var id) || id <= 0)
            return null;
        if (role == AuthRoles.Manager &&
            user.FindFirstValue(ManagerWorkspaceModes.ClaimType) is not (null or ManagerWorkspaceModes.Pc or ManagerWorkspaceModes.Phone))
            return null;

        var claimedName = user.FindFirstValue("display_name")?.Trim();
        if (string.IsNullOrEmpty(claimedName)) claimedName = user.Identity.Name?.Trim();
        var name = string.IsNullOrEmpty(claimedName) ? (role == AuthRoles.Employee ? "Employee" : "Manager") : claimedName;
        return new(role!, role == AuthRoles.Employee ? WorkflowLogSettingsModel.EmployeesAudience : WorkflowLogSettingsModel.ManagersAudience,
            id, name.Length <= 160 ? name : name[..160]);
    }

    public async Task<WorkflowAnalyticsDto> ReadAsync(string period, CancellationToken ct)
    {
        var now = clock.GetUtcNow().ToUniversalTime();
        var start = CalendarStart(period, now);
        var lower = start ?? DateTimeOffset.UnixEpoch;
        object[] Range() => [new SqliteParameter("@start", lower), new SqliteParameter("@end", now)];
        var settings = await workflowLogs.GetSettingsAsync(ct);
        var metadata = (await db.Database.SqlQueryRaw<CoverageRow>($"""
            SELECT
              (SELECT MIN(occurred_at_utc) FROM workflow_log_entry
               WHERE action IN ({Visits}) AND actor_role IN ('employee', 'manager')) AS RecordedFromUtc,
              (SELECT MIN(started_unix) FROM foreground_activity_session) AS SessionFromUnix
            """).ToListAsync(ct)).Single();

        // One grouped read drives both the chart and rankings, so a concurrent visit cannot appear in only one.
        // UTC prefixes avoid SQLite date rounding moving fractional timestamps into the next hour.
        var visits = await db.Database.SqlQueryRaw<VisitHourRow>($"""
            WITH filtered AS (
              SELECT id, occurred_at_utc, actor_role, actor_name, substr(occurred_at_utc, 1, 13) AS UtcHour,
                     actor_role || ':' || CASE
                       WHEN COALESCE(actor_employee_id, actor_manager_id) IS NOT NULL
                         THEN CAST(COALESCE(actor_employee_id, actor_manager_id) AS TEXT)
                       ELSE 'legacy:' || lower(trim(actor_name))
                     END AS ActorKey
              FROM workflow_log_entry
              WHERE action IN ({Visits}) AND actor_role IN ('employee', 'manager')
                AND occurred_at_utc >= @start AND occurred_at_utc < @end
            ), ranked AS (
              SELECT ActorKey, actor_role AS ActorRole, actor_name AS ActorName, UtcHour, occurred_at_utc AS LastAtUtc,
                     COUNT(*) OVER (PARTITION BY ActorKey, UtcHour) AS Visits,
                     ROW_NUMBER() OVER (PARTITION BY ActorKey, UtcHour ORDER BY occurred_at_utc DESC, id DESC) AS Recent
              FROM filtered
            )
            SELECT ActorKey, ActorRole, ActorName, UtcHour, LastAtUtc, Visits FROM ranked WHERE Recent = 1
            """, Range()).ToListAsync(ct);
        var people = visits.GroupBy(row => row.ActorKey)
            .Select(group =>
            {
                var latest = group.MaxBy(row => row.LastAtUtc)!;
                return new WorkflowAnalyticsPersonDto(group.Key, latest.ActorRole, latest.ActorName, group.Sum(row => row.Visits));
            })
            .OrderByDescending(person => person.Visits).ThenBy(person => person.ActorName, StringComparer.OrdinalIgnoreCase)
            .ThenBy(person => person.ActorKey, StringComparer.Ordinal).ToArray();

        var actions = (await db.Database.SqlQueryRaw<CountsRow>(ActionCountsSql, Range()).ToListAsync(ct)).Single();
        var sessions = (await db.Database.SqlQueryRaw<SessionRow>("""
            WITH measured AS (
              SELECT last_unix - started_unix AS Seconds
              FROM foreground_activity_session
              WHERE started_unix >= @start AND started_unix < @end
                AND last_unix > started_unix AND (is_closed = 1 OR last_unix < @closedBefore)
            ), ordered AS (
              SELECT Seconds, ROW_NUMBER() OVER (ORDER BY Seconds) AS Rank, COUNT(*) OVER () AS Total
              FROM measured
            )
            SELECT COUNT(*) AS MeasuredCount,
              AVG(CASE WHEN Rank IN ((Total + 1) / 2, (Total + 2) / 2) THEN Seconds END) AS MedianSeconds
            FROM ordered
            """, new SqliteParameter("@start", lower.ToUnixTimeSeconds()),
            new SqliteParameter("@end", now.ToUnixTimeSeconds()),
            new SqliteParameter("@closedBefore", now.ToUnixTimeSeconds() - MaximumGapSeconds)).ToListAsync(ct)).Single();

        return new(period, TimeZone, start, now, metadata.RecordedFromUtc, settings.IsEnabled, settings.Audience,
            people.Sum(person => person.Visits),
            people,
            Series(period, start, metadata.RecordedFromUtc, now, visits),
            new(actions.Swaps, actions.Corrections, actions.ManualShifts, actions.Vacations, actions.Availability, actions.Other),
            new(sessions.MedianSeconds, sessions.MeasuredCount,
                metadata.SessionFromUnix.HasValue ? DateTimeOffset.FromUnixTimeSeconds(metadata.SessionFromUnix.Value) : null));
    }

    private static DateTimeOffset? CalendarStart(string period, DateTimeOffset now)
    {
        var day = TimeZoneInfo.ConvertTime(now, Warsaw).Date;
        return period switch
        {
            "day" => WarsawMidnight(day),
            "week" => WarsawMidnight(day.AddDays(-(((int)day.DayOfWeek + 6) % 7))),
            "month" => WarsawMidnight(new DateTime(day.Year, day.Month, 1)),
            "all" => null,
            _ => throw new ArgumentOutOfRangeException(nameof(period)),
        };
    }

    private static DateTimeOffset WarsawMidnight(DateTime day) => new(TimeZoneInfo.ConvertTimeToUtc(
        DateTime.SpecifyKind(day, DateTimeKind.Unspecified), Warsaw));

    private static DateTimeOffset Bucket(string period, DateTimeOffset hour)
    {
        if (period == "day") return hour;
        var day = TimeZoneInfo.ConvertTime(hour, Warsaw).Date;
        return WarsawMidnight(period == "all" ? new DateTime(day.Year, day.Month, 1) : day);
    }

    private static IReadOnlyList<WorkflowAnalyticsPointDto> Series(string period, DateTimeOffset? start,
        DateTimeOffset? earliest, DateTimeOffset now, IReadOnlyList<VisitHourRow> visits)
    {
        if ((start ?? earliest) is not { } first) return [];
        var from = start ?? Bucket(period, first);
        var counts = visits.GroupBy(row => Bucket(period, DateTimeOffset.ParseExact(row.UtcHour, "yyyy-MM-dd HH",
                CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal)))
            .ToDictionary(group => group.Key, group => group.Sum(row => row.Visits));
        var points = new List<WorkflowAnalyticsPointDto>();
        while (from < now)
        {
            var localDay = TimeZoneInfo.ConvertTime(from, Warsaw).Date;
            var next = period switch
            {
                "day" => from.AddHours(1),
                "all" => WarsawMidnight(localDay.AddMonths(1)),
                _ => WarsawMidnight(localDay.AddDays(1)),
            };
            points.Add(new(from, next < now ? next : now, counts.GetValueOrDefault(from)));
            from = next;
        }
        return points;
    }

    private sealed class CoverageRow
    {
        public DateTimeOffset? RecordedFromUtc { get; set; }
        public long? SessionFromUnix { get; set; }
    }

    private sealed class VisitHourRow
    {
        public string ActorKey { get; set; } = "";
        public string ActorRole { get; set; } = "";
        public string ActorName { get; set; } = "";
        public string UtcHour { get; set; } = "";
        public DateTimeOffset LastAtUtc { get; set; }
        public long Visits { get; set; }
    }

    private sealed class CountsRow
    {
        public long Swaps { get; set; }
        public long Corrections { get; set; }
        public long ManualShifts { get; set; }
        public long Vacations { get; set; }
        public long Availability { get; set; }
        public long Other { get; set; }
    }

    private sealed class SessionRow
    {
        public long MeasuredCount { get; set; }
        public double? MedianSeconds { get; set; }
    }

    // ShiftSwapExecutionService emits the same "from schedule" prefix on overdue expiry, but
    // uses the system actor for expiry and the employee actor for an actual owner withdrawal.
    internal const string OwnerWithdrawal = "actor_role = 'employee' AND action LIKE 'Cancelled the shift swap from schedule %'";
    internal const string SwapActionPredicate = $"""
        action LIKE 'Published a shift swap from %'
        OR action LIKE 'Accepted exchange #%'
        OR action LIKE 'Accepted %''s shift from schedule %'
        OR action LIKE 'Rejected private shift swap #%'
        OR ({OwnerWithdrawal})
        OR action LIKE 'Cancelled the shift swap in %'
        OR action LIKE 'Deleted a % shift swap from %'
        OR action LIKE 'Deleted an accepted shift swap record from %'
        """;
    internal const string CorrectionActionPredicate = """
        action LIKE 'Requested a shift correction in %'
        OR action LIKE 'Approved %''s shift correction in %'
        OR action LIKE 'Rejected %''s shift correction in %'
        OR action LIKE 'Cancelled shift correction #%'
        """;

    private const string ActionCountsSql = $"""
        WITH classified AS (
          SELECT CASE
              WHEN action LIKE 'Published an open shift from %' OR action LIKE 'Cancelled the open shift in %'
                OR action LIKE 'Accepted an open shift from %' THEN 'manual'
              WHEN {SwapActionPredicate} THEN 'swaps'
              WHEN {CorrectionActionPredicate} THEN 'corrections'
              WHEN action LIKE 'Submitted vacation request %' OR action LIKE 'Approved vacation request %'
                OR action LIKE 'Rejected vacation request %' OR action LIKE 'Deleted vacation request %' THEN 'vacations'
              WHEN action LIKE 'Updated availability for %' OR action LIKE 'Created availability group %'
                OR action LIKE 'Updated availability group %' OR action LIKE 'Deleted availability group %'
                OR action LIKE 'Published availability group %' OR action LIKE 'Unpublished availability group %'
                THEN 'availability'
              ELSE 'other' END AS Category
          FROM workflow_log_entry
          WHERE occurred_at_utc >= @start AND occurred_at_utc < @end
            AND action NOT IN ('Opened platform', 'Opened platform via PWA', 'Opened platform via browser', 'Online', 'Logged in.')
        )
        SELECT COALESCE(SUM(Category = 'swaps'), 0) AS Swaps,
               COALESCE(SUM(Category = 'corrections'), 0) AS Corrections,
               COALESCE(SUM(Category = 'manual'), 0) AS ManualShifts,
               COALESCE(SUM(Category = 'vacations'), 0) AS Vacations,
               COALESCE(SUM(Category = 'availability'), 0) AS Availability,
               COALESCE(SUM(Category = 'other'), 0) AS Other
        FROM classified
        """;
}
