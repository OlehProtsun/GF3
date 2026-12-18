using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using GF3.Tests.Infrastructure;
using Microsoft.EntityFrameworkCore;
using WebApi.Services;

namespace GF3.Tests;

public sealed class AppActivityAnalyticsTests
{
    private static DateTimeOffset At(string iso) => DateTimeOffset.Parse(iso,
        System.Globalization.CultureInfo.InvariantCulture).ToUniversalTime();

    private sealed class FixedClock(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
    }

    private static WorkflowLogEntryModel Log(DateTimeOffset at, string action, string name = "Worker", int id = 5) =>
        new() { OccurredAtUtc = at, ActorRole = "employee", ActorEmployeeId = id, ActorName = name, Action = action };

    private static ForegroundActivitySessionModel Session(DateTimeOffset start, int duration, int id, bool closed = true) =>
        new() { ActorRole = "employee", ActorId = id, StartedUnix = start.ToUnixTimeSeconds(),
            LastUnix = start.ToUnixTimeSeconds() + duration, IsClosed = closed };

    private static async Task Coverage(AppDbContext db, DateTimeOffset first, bool full = true)
    {
        var unix = first.ToUnixTimeSeconds();
        long? floor = full ? unix : null;
        await db.Database.ExecuteSqlInterpolatedAsync($"""
            UPDATE schedule_modification_coverage SET started_unix = {unix}, workflow_complete_from_unix = {floor} WHERE id = 1
            """);
    }

    [Theory]
    [InlineData("2026-03-29T21:59:00Z", "2026-03-28T23:00:00Z", 23)]
    [InlineData("2026-10-25T22:59:00Z", "2026-10-24T22:00:00Z", 25)]
    public async Task DayUsesRealDstBucketsAndExactHalfOpenRanges(string stamp, string midnight, int count)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At(stamp); var first = At(midnight);
        await Coverage(db, first.AddDays(-3));
        db.WorkflowLogEntries.AddRange(Log(first.AddTicks(-1), "Opened platform"), Log(first, "Opened platform"),
            Log(first.AddHours(1).AddTicks(-1), "Opened platform via PWA"), Log(first.AddHours(1), "Opened platform via browser"),
            Log(now, "Opened platform"), Log(first, "Online"), Log(first, "Logged in."));
        await db.SaveChangesAsync();
        var report = await new AppActivitySummaryService(db, new FixedClock(now)).ReadAsync("day", null, null, false, default);
        Assert.Equal("Europe/Warsaw", report.TimeZone);
        Assert.Equal(first, report.FromUtc);
        Assert.Equal(count, report.Series.Count);
        Assert.Equal(3, report.Metrics.Visits);
        Assert.Equal(2, report.Series[0].Visits); Assert.Equal(1, report.Series[1].Visits);
        Assert.Equal(report.Metrics.Visits, report.Series.Sum(x => x.Visits));
        Assert.Null(report.MostVisits);
    }

    [Fact]
    public async Task SessionsBelongToTheirStartAndTrueMedianIsNotAverageOfBucketMedians()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var start = At("2026-12-13T23:00:00Z"); var now = start.AddDays(2).AddHours(12);
        await Coverage(db, start.AddDays(-10));
        db.ForegroundActivitySessions.AddRange(
            Session(start.AddSeconds(-10), 30, 1), // crosses lower boundary: belongs to previous week
            Session(start.AddSeconds(1), 10, 2), Session(start.AddSeconds(20), 11, 3),
            Session(start.AddSeconds(30), 12, 4), Session(start.AddDays(1).AddSeconds(-15), 100, 5),
            Session(start.AddDays(1), 301, 6, false), // stale, still a qualified fragment
            Session(now.AddSeconds(-25), 20, 7, false), Session(start, 0, 8),
            Session(now.AddSeconds(-45), 10, 9, false), Session(now, 0, 10),
            Session(now.AddDays(-1), 100000, 11)); // bad future completion cannot contribute
        await db.SaveChangesAsync();
        var report = await new AppActivitySummaryService(db, new FixedClock(now)).ReadAsync("week", null, null, false, default);
        Assert.Equal(start, report.FromUtc); Assert.Equal(start.AddDays(-7), report.PreviousFromUtc);
        Assert.Equal(now.AddDays(-7), report.PreviousToUtc);
        Assert.Equal(5, report.Metrics.MeasuredSessions); Assert.Equal(434, report.Metrics.TotalSeconds);
        Assert.Equal(10, report.Metrics.MinSeconds); Assert.Equal(301, report.Metrics.MaxSeconds);
        Assert.Equal(12d, report.Metrics.MedianSeconds);
        Assert.Equal(11.5, report.Series[0].MedianSeconds); Assert.Equal(301d, report.Series[1].MedianSeconds);
        Assert.Null(report.Series[2].MedianSeconds);
    }

    [Fact]
    public async Task CustomComparesPreviousLocalCalendarDaysEvenAcrossDst()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-04-04T10:00:00Z");
        var from = new DateOnly(2026, 3, 29); var to = from.AddDays(1);
        var start = At("2026-03-28T23:00:00Z"); var end = At("2026-03-30T22:00:00Z");
        await Coverage(db, start.AddDays(-4));
        db.WorkflowLogEntries.AddRange(Log(start.AddHours(-2), "Opened platform", "Old"),
            Log(start, "Opened platform", "Before rename"), Log(end.AddTicks(-1), "Opened platform", "New name"),
            Log(end, "Opened platform"), Log(start, "Requested a shift correction in schedule A"),
            Log(start, "Rejected Example's shift correction in A"), Log(start, "Accepted exchange #6"),
            Log(start, "Accepted an open shift from schedule A"), Log(start, "Online"));
        db.ForegroundActivitySessions.Add(Session(end.AddSeconds(-10), 30, 2)); // full fragment, previous interval's start
        await db.SaveChangesAsync();
        var eventStart = start.ToUnixTimeSeconds(); var eventEnd = end.ToUnixTimeSeconds();
        await db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO schedule_modification_event VALUES ('example', {eventStart}, 8, 3), ('at-end', {eventEnd}, 9, 7)
            """);
        var analytics = new AppActivitySummaryService(db, new FixedClock(now));
        var report = await analytics.ReadAsync("custom", from, to, true, default);
        Assert.Equal(start, report.FromUtc); Assert.Equal(end, report.ToUtc);
        Assert.Equal(At("2026-03-26T23:00:00Z"), report.PreviousFromUtc); Assert.Equal(start, report.PreviousToUtc);
        Assert.Equal(2, report.Metrics.Visits); Assert.Equal(2, report.Metrics.Corrections); Assert.Equal(1, report.Metrics.Swaps);
        Assert.Equal(8, report.Metrics.AutomaticModifications); Assert.Equal(3, report.Metrics.ManualModifications);
        Assert.Equal(30, report.Metrics.TotalSeconds); Assert.Equal(100d, report.ChangePercent.Visits);
        Assert.Null(report.ChangePercent.Swaps); Assert.Null(report.ChangePercent.TotalSeconds);
        Assert.False(report.Coverage.IsPartial);
        var person = Assert.Single(report.MostVisits!); Assert.Equal("New name", person.Name); Assert.Equal(2, person.Visits);
        Assert.Null((await analytics.ReadAsync("custom", from, to, false, default)).MostVisits);
    }

    [Fact]
    public async Task RetentionAndPolicyCoverageAllowsOnlyObservedComparisonsAndNeverFictitiousZeros()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-12-18T12:00:00Z"); var old = new DateOnly(2026, 12, 10);
        await Coverage(db, now.AddMinutes(-60));
        var analytics = new AppActivitySummaryService(db, new FixedClock(now));
        var unknown = await analytics.ReadAsync("custom", old, old, false, default);
        Assert.Null(unknown.Metrics.Visits); Assert.Null(unknown.Metrics.ManualModifications);
        Assert.Null(unknown.Metrics.TotalSeconds); Assert.Null(unknown.Metrics.MedianSeconds);
        Assert.Equal(0, unknown.Metrics.MeasuredSessions); Assert.True(unknown.Coverage.IsPartial);
        var observed = await analytics.ReadAsync("day", null, null, false, default);
        Assert.Null(observed.Metrics.Visits); Assert.Null(observed.Metrics.AutomaticModifications);
        Assert.Equal(0, observed.Series[^1].Visits); // this individual bucket is fully covered
        await Coverage(db, now.AddDays(-1));
        var fullyObserved = await analytics.ReadAsync("day", null, null, false, default);
        Assert.Equal(0, fullyObserved.Metrics.Visits); Assert.Equal(0, fullyObserved.Metrics.AutomaticModifications);
        Assert.Null(observed.Metrics.MinSeconds); Assert.Null(observed.ChangePercent.Visits);
        db.WorkflowLogEntries.AddRange(Log(now.AddMinutes(-30), "Opened platform"), Log(now.AddDays(-1).AddHours(-1), "Opened platform"));
        await db.SaveChangesAsync();
        await Coverage(db, now.AddMonths(-1), full: false); // pause, restricted audience or historic uncertainty
        var limited = await analytics.ReadAsync("day", null, null, false, default);
        Assert.Equal(1, limited.Metrics.Visits); Assert.Equal(0d, limited.ChangePercent.Visits);
        Assert.Equal("recorded", limited.Comparison!.Quality.Visits); Assert.True(limited.Coverage.IsPartial);
        var all = await analytics.ReadAsync("all", null, null, false, default);
        Assert.Null(all.PreviousFromUtc); Assert.Null(all.PreviousToUtc); Assert.Null(all.ChangePercent.Visits);
        Assert.NotNull(all.Comparison); Assert.Null(all.Comparison.ChangePercent.Visits);
    }

    [Fact]
    public async Task LiveReportNeverResurrectsExcludedOrPurgedRecords()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-12-18T12:00:00Z");
        var clock = new FixedClock(now); var notifier = new NoopRealtimeNotifier();
        var logs = new WorkflowLogService(db, notifier, timeProvider: clock);
        var capture = new WorkflowAnalyticsService(db, clock, logs, notifier);
        var report = new AppActivitySummaryService(db, clock);
        var employee = new System.Security.Claims.ClaimsPrincipal(new System.Security.Claims.ClaimsIdentity(
            [new(System.Security.Claims.ClaimTypes.Role, "employee"), new("employee_id", "23")], "test"));
        await Coverage(db, now.AddMonths(-1));
        var at = now.AddHours(-1); var start = at.ToUnixTimeSeconds();
        db.WorkflowLogEntries.Add(Log(at, "Opened platform"));
        db.ForegroundActivitySessions.Add(Session(at.AddSeconds(-5), 30, 2));
        await db.SaveChangesAsync();
        await db.Database.ExecuteSqlInterpolatedAsync(
            $"INSERT INTO schedule_modification_event VALUES ('range-delete', {start}, 2, 1)");
        var historic = start - 86400;
        await db.Database.ExecuteSqlInterpolatedAsync(
            $"INSERT INTO schedule_modification_event VALUES ('full-delete', {historic}, 9, 6)");
        await logs.UpdateSettingsAsync(true, WorkflowLogSettingsModel.ManagersAudience);
        await capture.RecordVisitAsync(employee, "browser", default);
        await capture.RecordForegroundAsync(employee, default);
        await logs.UpdateSettingsAsync(false, WorkflowLogSettingsModel.AllAudience);
        await capture.RecordVisitAsync(employee, "pwa", default);
        Assert.Equal(1, await db.WorkflowLogEntries.CountAsync());
        Assert.Equal(1, await db.ForegroundActivitySessions.CountAsync());
        Assert.Equal(1, await logs.DeleteRangeAsync(at, at.AddSeconds(1)));
        var after = await report.ReadAsync("day", null, null, false, default);
        Assert.Null(after.Metrics.Visits); Assert.Equal(0, after.Metrics.MeasuredSessions);
        Assert.Null(after.Metrics.TotalSeconds); Assert.Null(after.Metrics.AutomaticModifications);
        Assert.Null(after.ChangePercent.Visits);
        Assert.Equal(9, (await report.ReadAsync("all", null, null, false, default)).Metrics.AutomaticModifications);
        await logs.DeleteAllAsync();
        Assert.Null((await report.ReadAsync("all", null, null, false, default)).Metrics.AutomaticModifications);

        // A normally migrated database always has row #1. If damaged/absent, the existing
        // foreground and visit writers require EXISTS and do not capture; never claim coverage.
        await Coverage(db, now.AddMonths(-1));
        await db.Database.ExecuteSqlRawAsync("DELETE FROM workflow_log_settings");
        await capture.RecordVisitAsync(employee, "browser", default);
        await capture.RecordForegroundAsync(employee, default);
        var missing = await report.ReadAsync("day", null, null, false, default);
        Assert.True(missing.Coverage.IsPartial); Assert.Null(missing.Metrics.Visits);
        Assert.Equal(0, await db.WorkflowLogEntries.CountAsync());
        Assert.Equal(0, await db.ForegroundActivitySessions.CountAsync());
    }

    [Fact]
    public async Task RecreatingDefaultLoggingPolicyNeverBackdatesObservedZero()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-12-18T12:00:00Z");
        var clock = new FixedClock(now);
        var logs = new WorkflowLogService(db, new NoopRealtimeNotifier(), timeProvider: clock);
        var report = new AppActivitySummaryService(db, clock);
        var historic = new DateOnly(2026, 12, 17);
        await Coverage(db, now.AddMonths(-1));
        await db.Database.ExecuteSqlRawAsync("DELETE FROM workflow_log_settings");

        var missing = await report.ReadAsync("custom", historic, historic, false, default);
        Assert.True(missing.Coverage.IsPartial);
        Assert.Null(missing.Metrics.Visits);
        Assert.Null(missing.Metrics.SwapPublished);

        var restored = await logs.UpdateSettingsAsync(true, WorkflowLogSettingsModel.AllAudience);
        Assert.True(restored.IsEnabled);
        Assert.Equal(WorkflowLogSettingsModel.AllAudience, restored.Audience);
        var repaired = await report.ReadAsync("custom", historic, historic, false, default);
        Assert.True(repaired.Coverage.IsPartial);
        Assert.Null(repaired.Metrics.Visits);
        Assert.Null(repaired.Metrics.SwapPublished);
        Assert.Null(repaired.ChangePercent.Visits);
    }

    [Theory]
    [InlineData("custom", "2025-01-01", "2026-04-01")]
    [InlineData("custom", "2026-12-19", "2026-12-20")]
    [InlineData("custom", "2026-12-10", "2026-12-09")]
    [InlineData("custom", null, "2026-12-09")]
    [InlineData("day", "2026-12-01", null)]
    [InlineData("custom", "0001-01-01", "0001-01-01")]
    [InlineData("custom", "9999-12-31", "9999-12-31")]
    [InlineData("yearly", null, null)]
    [InlineData("year", "2026-01-01", "2026-12-01")]
    public async Task RejectsInvalidRanges(string period, string? from, string? to)
    {
        // Rejected before opening a database; no migration or fixtures required.
        await using var db = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite("Data Source=:memory:").Options);
        var service = new AppActivitySummaryService(db, new FixedClock(At("2026-12-18T12:00:00Z")));
        static DateOnly? Day(string? s) => s is null ? null : DateOnly.ParseExact(s, "yyyy-MM-dd");
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => service.ReadAsync(period, Day(from), Day(to), false, default));
    }

    [Fact]
    public async Task LongRangeIsBoundedAndPartialMonthDoesNotInventComparableDays()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var service = new AppActivitySummaryService(db, new FixedClock(At("2026-03-31T12:00:00Z")));
        await Coverage(db, At("2025-01-01T00:00:00Z"));
        db.WorkflowLogEntries.AddRange(Log(At("2026-02-14T11:00:00Z"), "Opened platform"),
            Log(At("2026-03-14T11:00:00Z"), "Opened platform"));
        await db.SaveChangesAsync();
        var month = await service.ReadAsync("month", null, null, false, default);
        Assert.Null(month.ChangePercent.Visits); Assert.Equal(At("2026-02-28T23:00:00Z"), month.PreviousToUtc);
        var year = await service.ReadAsync("custom", new(2025, 4, 1), new(2026, 3, 31), false, default);
        Assert.InRange(year.Series.Count, 52, 54);
        Assert.Equal(2, year.Series.Sum(x => x.Visits)); Assert.Equal(year.ToUtc, year.Series[^1].ToUtc);
    }
}
