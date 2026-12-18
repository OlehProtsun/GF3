using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using GF3.Tests.Infrastructure;
using Microsoft.EntityFrameworkCore;
using WebApi.Services;

namespace GF3.Tests;

public sealed class AppActivityModificationComparisonTests
{
    private static DateTimeOffset At(string iso) => DateTimeOffset.Parse(iso,
        System.Globalization.CultureInfo.InvariantCulture).ToUniversalTime();

    private sealed class Clock(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
    }

    private static Task Coverage(AppDbContext db, DateTimeOffset modifications, DateTimeOffset workflow)
    {
        var m = modifications.ToUnixTimeSeconds();
        var w = workflow.ToUnixTimeSeconds();
        return db.Database.ExecuteSqlInterpolatedAsync(
            $"UPDATE schedule_modification_coverage SET started_unix={m}, workflow_complete_from_unix={w} WHERE id=1");
    }

    private static ScheduleModificationEvent Changes(string key, DateTimeOffset when, int automatic, int manual) =>
        new() { OperationId = key, OccurredUnix = when.ToUnixTimeSeconds(), AutomaticCount = automatic, ManualCount = manual };

    private static WorkflowLogEntryModel Log(DateTimeOffset when, string action = "Opened platform") =>
        new() { OccurredAtUtc = when, ActorRole = "employee", ActorEmployeeId = 32, ActorName = "Synthetic", Action = action };

    [Theory]
    [InlineData("day", "2026-12-17T10:00:00Z")]
    [InlineData("week", "2026-12-11T10:00:00Z")]
    [InlineData("month", "2026-11-18T10:00:00Z")]
    [InlineData("year", "2025-12-18T10:00:00Z")]
    [InlineData("custom", "2026-12-15T10:00:00Z")]
    public async Task ScheduleComparisonUsesCommittedCellCountsInAllMatchingPeriods(string period, string previousSample)
    {
        var now = At("2026-12-18T14:00:00Z");
        var before = At(previousSample);
        var current = now.AddHours(-2);
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        await Coverage(db, before.AddDays(-400), now.AddMinutes(-20)); // independent from workflow coverage
        db.ScheduleModificationEvents.AddRange(Changes("old-a", before, 4, 0), Changes("old-m", before, 0, 2),
            Changes("current-mixed", current, 2, 4), Changes("current-m", current.AddMinutes(2), 0, 3),
            Changes("not-in-range", now, 1000, 1000));
        db.WorkflowLogEntries.AddRange(Log(before), Log(current), Log(current.AddHours(1)),
            Log(current, "Accepted exchange #3"), Log(before, "Requested a shift correction in schedule A"));
        await db.SaveChangesAsync();

        var custom = period == "custom";
        var snapshot = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync(period,
            custom ? new DateOnly(2026, 12, 16) : null, custom ? new DateOnly(2026, 12, 18) : null, false, default);
        var comparison = snapshot.Comparison!;
        Assert.Equal(9L, snapshot.Metrics.ScheduleModifications);
        Assert.Equal((9L, 2L, 7L), (comparison.Metrics.ScheduleModifications,
            comparison.Metrics.AutomaticModifications, comparison.Metrics.ManualModifications));
        Assert.Equal((50d, -50d, 250d), (comparison.ChangePercent.ScheduleModifications,
            comparison.ChangePercent.AutomaticModifications, comparison.ChangePercent.ManualModifications));
        Assert.Equal(comparison.ChangePercent.ScheduleModifications, snapshot.ChangePercent.ScheduleModifications);
        Assert.Equal("complete", comparison.Quality.ScheduleModifications);
        Assert.Equal("complete", comparison.Quality.AutomaticModifications);
        Assert.Equal("complete", comparison.Quality.ManualModifications);
        Assert.Equal("recorded", comparison.Quality.Visits);
        Assert.Null(snapshot.MostVisits);
    }

    [Fact]
    public async Task PartialLedgerShowsObservedTotalWithoutSubstitutingZeroForMissingSubtype()
    {
        var now = At("2026-12-18T14:00:00Z");
        var before = now.AddDays(-1).AddHours(-1);
        var current = now.AddHours(-1);
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        await Coverage(db, now.AddMinutes(-20), before.AddDays(-3));
        db.ScheduleModificationEvents.AddRange(Changes("prior", before, 4, 6), Changes("today", current, 8, 0));
        db.WorkflowLogEntries.AddRange(Log(before), Log(current), Log(current.AddMinutes(2)));
        await db.SaveChangesAsync();

        var snapshot = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("day", null, null, false, default);
        var cp = snapshot.Comparison!;
        Assert.Equal(8L, cp.Metrics.ScheduleModifications);
        Assert.Null(cp.Metrics.ManualModifications);
        Assert.Equal(-20d, cp.ChangePercent.ScheduleModifications);
        Assert.Equal(100d, cp.ChangePercent.AutomaticModifications);
        Assert.Null(cp.ChangePercent.ManualModifications);
        Assert.Equal("recorded", cp.Quality.ScheduleModifications);
        Assert.Null(cp.Quality.ManualModifications);
        Assert.Equal("complete", cp.Quality.Visits);
        Assert.True(snapshot.Coverage.IsPartial);
    }

    [Fact]
    public async Task LedgerQualityRespectsCurrentCapturePolicyAndNeverDividesByZero()
    {
        var now = At("2026-12-18T14:00:00Z");
        var before = now.AddDays(-1).AddHours(-1);
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        await Coverage(db, before.AddDays(-3), before.AddDays(-3));
        db.ScheduleModificationEvents.Add(Changes("prior", before, 2, 0));
        db.WorkflowLogEntries.Add(Log(now.AddHours(-1), "Accepted exchange #3"));
        await db.SaveChangesAsync();

        var service = new AppActivitySummaryService(db, new Clock(now));
        var verified = (await service.ReadAsync("day", null, null, false, default)).Comparison!;
        Assert.Equal(0L, verified.Metrics.ScheduleModifications);
        Assert.Equal(-100d, verified.ChangePercent.ScheduleModifications);
        Assert.Equal(-100d, verified.ChangePercent.AutomaticModifications);
        Assert.Null(verified.ChangePercent.ManualModifications);
        Assert.Equal("complete", verified.Quality.ScheduleModifications);

        // Update the shared capture policy in this isolated test only. Even before its audit hook
        // advances the floor, read-side gating cannot turn missing events into observed zeroes.
        await db.Database.ExecuteSqlRawAsync("UPDATE workflow_log_settings SET is_enabled=0 WHERE id=1");
        var uncertain = (await service.ReadAsync("day", null, null, false, default)).Comparison!;
        Assert.Null(uncertain.Metrics.ScheduleModifications);
        Assert.Null(uncertain.ChangePercent.ScheduleModifications);
        Assert.Null(uncertain.Quality.ScheduleModifications);
    }

    [Fact]
    public async Task AllTimeKeepsLedgerLifetimeAndComparesASeparateThirtyDaySubset()
    {
        var now = At("2026-03-30T10:00:00Z");
        var end = At("2026-03-29T22:00:00Z"); var mid = At("2026-02-27T23:00:00Z"); var previous = mid.AddDays(-30);
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        await Coverage(db, previous.AddDays(-10), now.AddHours(-1));
        db.ScheduleModificationEvents.AddRange(
            Changes("earlier", previous.AddSeconds(-1), 6, 4), Changes("comparison-before", previous, 4, 2),
            Changes("comparison-current", mid, 2, 7), Changes("current-partial-day", end, 15, 5),
            Changes("boundary-now", now, 100, 100));
        await db.SaveChangesAsync();

        var report = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("all", null, null, false, default);
        Assert.Equal(45L, report.Metrics.ScheduleModifications);
        Assert.Null(report.ChangePercent.ScheduleModifications);
        Assert.Null(report.ChangePercent.AutomaticModifications);
        Assert.Null(report.ChangePercent.ManualModifications);
        var comparison = report.Comparison!;
        Assert.Equal((mid, end, previous, mid), (comparison.FromUtc, comparison.ToUtc, comparison.PreviousFromUtc, comparison.PreviousToUtc));
        Assert.Equal((9L, 2L, 7L), (comparison.Metrics.ScheduleModifications,
            comparison.Metrics.AutomaticModifications, comparison.Metrics.ManualModifications));
        Assert.Equal((50d, -50d, 250d), (comparison.ChangePercent.ScheduleModifications,
            comparison.ChangePercent.AutomaticModifications, comparison.ChangePercent.ManualModifications));
        Assert.Equal("complete", comparison.Quality.ScheduleModifications);
    }
}
