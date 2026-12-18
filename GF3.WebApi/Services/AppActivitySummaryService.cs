using System.Globalization;
using System.Text.Json;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.AppActivity;

namespace WebApi.Services;

/// <summary>Single installation-wide, read-only report. Visits are app visits, not logins or presence.
/// Sessions belong to their start interval (including fragments that run across its upper boundary).</summary>
public sealed partial class AppActivitySummaryService(AppDbContext db, TimeProvider clock)
{
    public async Task<AppActivitySummaryDto> ReadAsync(string period, DateOnly? from, DateOnly? to,
        bool includeRanking, CancellationToken ct)
    {
        var now = clock.GetUtcNow().ToUniversalTime();
        var selection = SelectPeriod(period, from, to, now);
        if (db.Database.CurrentTransaction is not null)
            return await ProjectAsync(period, selection, now, includeRanking, ct);

        // A deferred SQLite read snapshot keeps KPIs, chart, ranking and policy/retention consistent.
        // Do not reserve a writer lock on the request path.
        await db.Database.OpenConnectionAsync(ct);
        try
        {
            var connection = (SqliteConnection)db.Database.GetDbConnection();
            using var transaction = connection.BeginTransaction(deferred: true);
            await using var bound = await db.Database.UseTransactionAsync(transaction, ct);
            var report = await ProjectAsync(period, selection, now, includeRanking, ct);
            transaction.Commit();
            return report;
        }
        finally { await db.Database.CloseConnectionAsync(); }
    }

    private async Task<AppActivitySummaryDto> ProjectAsync(string period, Selection selection, DateTimeOffset now,
        bool includeRanking, CancellationToken ct)
    {
        var coverage = (await db.Database.SqlQueryRaw<CoverageRow>(CoverageSql,
            P("@now", now), P("@endSecond", CeilingSecond(now)), P("@all", period == "all" ? 1 : 0)).ToListAsync(ct)).Single();
        var continuous = coverage.FullPolicy != 0 ? Unix(coverage.CompleteFrom) : null;
        var modStart = Unix(coverage.ModStart);
        var sessionsFrom = Unix(coverage.SessionsFrom);
        var knownVisits = Earliest(coverage.VisitsFrom, continuous);
        var knownActions = Earliest(coverage.ActionsFrom, continuous);
        var knownSessions = Earliest(sessionsFrom, continuous);
        var firstDatum = Earliest(knownVisits, knownActions, knownSessions, modStart, Unix(coverage.FirstMod));
        var range = selection.Current ?? new Interval(firstDatum ?? now, now);
        var buckets = CreateBuckets(range, period);
        const int reportWindow = -1, previousWindow = -2, comparisonWindow = -3;
        var windows = buckets.Select((b, i) => Window(i, b)).Append(Window(reportWindow, range)).ToList();
        if (selection.Comparison is { } interval)
        {
            windows.Add(Window(previousWindow, interval.Previous));
            if (interval.Current != range) windows.Add(Window(comparisonWindow, interval.Current));
        }
        var bounds = JsonSerializer.Serialize(windows);
        var counts = (await db.Database.SqlQueryRaw<CountsRow>(CountsSql, P("@bounds", bounds)).ToListAsync(ct))
            .ToDictionary(x => x.I);
        var spans = (await db.Database.SqlQueryRaw<DurationRow>(DurationsSql, P("@bounds", bounds),
            P("@nowSecond", now.ToUnixTimeSeconds()), P("@stale", now.ToUnixTimeSeconds() - WorkflowAnalyticsService.MaximumGapSeconds))
            .ToListAsync(ct)).ToDictionary(x => x.I);
        var modificationCounts = (await db.Database.SqlQueryRaw<ModRow>(ModificationCountsSql, P("@bounds", bounds))
            .ToListAsync(ct)).ToDictionary(x => x.I);

        long? Observed(long count, DateTimeOffset? known, Interval interval) =>
            count > 0 || (known is { } k && k <= interval.Start && interval.Start < interval.End) ? count : null;
        CountsRow Count(int i) => counts.GetValueOrDefault(i) ?? new();
        DurationRow Span(int i) => spans.GetValueOrDefault(i) ?? new();
        // The schedule ledger has its own coverage start. Do not infer it from workflow-event
        // continuity, but still respect the current shared capture policy and actual retained rows.
        var knownMod = coverage.FullPolicy != 0 ? modStart : null;
        ModRow Modifications(int i) => modificationCounts.GetValueOrDefault(i) ?? new();
        AppActivityMetricsDto Metrics(int key, Interval interval)
        {
            var c = Count(key); var s = Span(key); var modifications = Modifications(key);
            return new(Observed(c.Visits, continuous, interval), Observed(c.Swaps, continuous, interval),
                Observed(c.Corrections, continuous, interval), s.Total, s.N, s.Median, s.Min, s.Max,
                Observed(modifications.Automatic, knownMod, interval), Observed(modifications.Manual, knownMod, interval),
                Observed(modifications.Total, knownMod, interval),
                Observed(c.SwapPublished, continuous, interval), Observed(c.SwapAccepted, continuous, interval),
                Observed(c.SwapRejectedOrCancelled, continuous, interval), Observed(c.CorrectionAccepted, continuous, interval),
                Observed(c.CorrectionRejectedOrCancelled, continuous, interval));
        }

        var measured = Metrics(reportWindow, range);
        AppActivityComparisonDto? comparison = null;
        if (selection.Comparison is { } comparisonBounds)
        {
            var current = comparisonBounds.Current;
            var previous = comparisonBounds.Previous;
            var focus = current == range ? measured : Metrics(comparisonWindow, current);
            var prevCount = Count(previousWindow); var prevSpan = Span(previousWindow);
            var prevMod = Modifications(previousWindow);
            var complete = continuous is { } floor && floor <= current.Start && floor <= previous.Start;
            var modificationsComplete = knownMod is { } modFloor && modFloor <= current.Start && modFloor <= previous.Start;
            var visits = Compare(focus.Visits, prevCount.Visits, complete);
            var swaps = Compare(focus.Swaps, prevCount.Swaps, complete);
            var corrections = Compare(focus.Corrections, prevCount.Corrections, complete);
            var active = Compare(focus.TotalSeconds, prevSpan.Total, complete);
            var median = Compare(focus.MedianSeconds, prevSpan.Median, complete);
            var mod = Compare(focus.ScheduleModifications, prevMod.Total, modificationsComplete);
            var automatic = Compare(focus.AutomaticModifications, prevMod.Automatic, modificationsComplete);
            var manual = Compare(focus.ManualModifications, prevMod.Manual, modificationsComplete);
            comparison = new(current.Start, current.End, previous.Start, previous.End, focus,
                new(visits.Delta, swaps.Delta, corrections.Delta, active.Delta, median.Delta, mod.Delta, automatic.Delta, manual.Delta),
                new(visits.Quality, swaps.Quality, corrections.Quality, active.Quality, median.Quality,
                    mod.Quality, automatic.Quality, manual.Quality));
        }
        // Never attach a 30-day or trimmed comparison delta to a different headline total.
        var deltas = period != "all" && selection.Comparison?.Current == range
            ? comparison!.ChangePercent : new(null, null, null, null, null);
        IReadOnlyList<AppActivityPersonDto>? people = null;
        if (includeRanking)
            people = (await db.Database.SqlQueryRaw<RankRow>(RankingSql, P("@start", range.Start), P("@end", range.End))
                .ToListAsync(ct)).Select(x => new AppActivityPersonDto(x.Name, x.Visits)).ToArray();

        var series = buckets.Select((b, i) => new AppActivityPointDto(b.Start, b.End,
            Observed(Count(i).Visits, continuous, b), Span(i).Median, Observed(Count(i).Swaps, continuous, b),
            Observed(Count(i).Corrections, continuous, b))).ToArray();
        var partial = continuous is null || continuous > range.Start || knownMod is null || knownMod > range.Start;
        return new(period, ZoneName, selection.Current?.Start, range.End,
            period == "all" ? null : comparison?.PreviousFromUtc, period == "all" ? null : comparison?.PreviousToUtc,
            measured, deltas, series, new(knownVisits, knownSessions, modStart, partial), people, comparison);
    }

    private static (double? Delta, string? Quality) Compare(double? current, double? previous, bool complete)
    {
        if (current is not { } value || previous is not > 0 || (!complete && value <= 0))
            return (null, null);
        // Without continuous coverage, two positive samples can describe differences in the
        // retained records only. Never infer a zero, force a denominator, or assert full coverage.
        var delta = Math.Round(100d * (value - previous.Value) / previous.Value, 1, MidpointRounding.AwayFromZero);
        return (delta == 0 ? 0 : delta, complete ? "complete" : "recorded");
    }

    private static SqliteParameter P(string key, object value) => new(key, value);
    private static DateTimeOffset? Unix(long? value) => value.HasValue ? DateTimeOffset.FromUnixTimeSeconds(value.Value) : null;
    private static DateTimeOffset? Earliest(params DateTimeOffset?[] times) => times.Min();
    private static long CeilingSecond(DateTimeOffset t) =>
        t.ToUnixTimeSeconds() + (t.UtcTicks % TimeSpan.TicksPerSecond == 0 ? 0 : 1);
    // Match Microsoft.Data.Sqlite's DateTimeOffset TEXT binding precisely. Never truncate event timestamps
    // using strftime(): it can round the last tick of an hour into the following bucket.
    private static WindowRow Window(int i, Interval b) => new(i, SqlText(b.Start), SqlText(b.End),
        CeilingSecond(b.Start), CeilingSecond(b.End));
    private static string SqlText(DateTimeOffset t) =>
        t.UtcDateTime.ToString("yyyy-MM-dd HH:mm:ss.FFFFFFF", CultureInfo.InvariantCulture) + "+00:00";

    private sealed record WindowRow(int I, string S, string E, long U, long V);
    private sealed class CoverageRow
    {
        public DateTimeOffset? VisitsFrom { get; set; }
        public DateTimeOffset? ActionsFrom { get; set; }
        public long? SessionsFrom { get; set; }
        public long? ModStart { get; set; }
        public long? FirstMod { get; set; }
        public long? CompleteFrom { get; set; }
        public long FullPolicy { get; set; }
    }
    private sealed class CountsRow
    {
        public int I { get; set; }
        public long Visits { get; set; }
        public long Swaps { get; set; }
        public long Corrections { get; set; }
        public long SwapPublished { get; set; }
        public long SwapAccepted { get; set; }
        public long SwapRejectedOrCancelled { get; set; }
        public long CorrectionAccepted { get; set; }
        public long CorrectionRejectedOrCancelled { get; set; }
    }
    private sealed class DurationRow
    {
        public int I { get; set; }
        public long N { get; set; }
        public long? Total { get; set; }
        public long? Min { get; set; }
        public long? Max { get; set; }
        public double? Median { get; set; }
    }
    private sealed class ModRow
    {
        public int I { get; set; }
        public long Automatic { get; set; }
        public long Manual { get; set; }
        public long Total => Automatic + Manual;
    }
    private sealed class RankRow
    {
        public string Name { get; set; } = "";
        public long Visits { get; set; }
    }
}
