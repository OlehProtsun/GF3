using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using GF3.Tests.Infrastructure;
using Microsoft.EntityFrameworkCore;
using PdfSharp.Pdf.IO;
using WebApi.Services;

namespace GF3.Tests;

public sealed class AppActivityComparisonTests
{
    private static DateTimeOffset At(string iso) => DateTimeOffset.Parse(iso,
        System.Globalization.CultureInfo.InvariantCulture).ToUniversalTime();

    private sealed class Clock(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
    }

    private static WorkflowLogEntryModel Log(DateTimeOffset at, string action = "Opened platform") =>
        new() { OccurredAtUtc = at, ActorRole = "employee", ActorEmployeeId = 32, ActorName = "Synthetic", Action = action };
    private static ForegroundActivitySessionModel Session(DateTimeOffset at, int seconds) =>
        new() { ActorRole = "employee", ActorId = 32, StartedUnix = at.ToUnixTimeSeconds(),
            LastUnix = at.ToUnixTimeSeconds() + seconds, IsClosed = true };

    private static Task Floor(AppDbContext db, DateTimeOffset instant)
    {
        var ticks = instant.ToUnixTimeSeconds();
        return db.Database.ExecuteSqlInterpolatedAsync($"UPDATE schedule_modification_coverage SET workflow_complete_from_unix={ticks}");
    }

    [Theory]
    [InlineData("day", "2026-12-17T10:00:00Z")]
    [InlineData("week", "2026-12-11T10:00:00Z")]
    [InlineData("month", "2026-11-18T10:00:00Z")]
    [InlineData("year", "2025-12-18T10:00:00Z")]
    [InlineData("custom", "2026-12-15T10:00:00Z")]
    public async Task PartialHistoryShowsOnlyMetricsWithTwoObservedPositiveValues(string period, string previousSample)
    {
        var now = At("2026-12-18T14:00:00Z"); var before = At(previousSample); var current = now.AddHours(-2);
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        await Floor(db, now.AddMinutes(-20));
        db.WorkflowLogEntries.AddRange(Log(before), Log(current), Log(current.AddHours(-1)),
            Log(current, "Accepted exchange #3"), Log(before, "Requested a shift correction in schedule A"));
        db.ForegroundActivitySessions.AddRange(Session(before, 20), Session(current, 30));
        await db.SaveChangesAsync();

        var custom = period == "custom";
        var snapshot = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync(period,
            custom ? new DateOnly(2026, 12, 16) : null, custom ? new DateOnly(2026, 12, 18) : null, false, default);
        var comparison = Assert.IsType<WebApi.Contracts.AppActivity.AppActivityComparisonDto>(snapshot.Comparison);
        Assert.Equal(100d, comparison.ChangePercent.Visits);
        Assert.Equal("recorded", comparison.Quality.Visits);
        Assert.Equal(50d, comparison.ChangePercent.TotalSeconds);
        Assert.Equal(50d, comparison.ChangePercent.MedianSeconds);
        Assert.Equal("recorded", comparison.Quality.TotalSeconds);
        Assert.Equal("recorded", comparison.Quality.MedianSeconds);
        Assert.Null(comparison.ChangePercent.Swaps);
        Assert.Null(comparison.ChangePercent.Corrections);
        Assert.Null(comparison.Quality.Swaps);
        Assert.Null(comparison.Quality.Corrections);
        Assert.Null(comparison.Metrics.Corrections);
        Assert.Null(snapshot.MostVisits);
        Assert.Equal(now, comparison.ToUtc);
        Assert.True(snapshot.Coverage.IsPartial);
    }

    [Fact]
    public async Task CoveredZeroCurrentShowsMinusOneHundredButZeroBaselineAndMissingDurationsDoNot()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-12-18T14:00:00Z");
        var prior = now.AddDays(-1).AddHours(-3);
        await Floor(db, now.AddDays(-5));
        db.WorkflowLogEntries.AddRange(Log(prior), Log(now.AddHours(-2), "Accepted exchange #7"));
        db.ForegroundActivitySessions.Add(Session(prior, 25));
        await db.SaveChangesAsync();

        var report = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("day", null, null, false, default);
        var cp = report.Comparison!;
        Assert.Equal(0, cp.Metrics.Visits);
        Assert.Equal(-100, cp.ChangePercent.Visits);
        Assert.Equal("complete", cp.Quality.Visits);
        Assert.Null(cp.ChangePercent.Swaps);
        Assert.Null(cp.Quality.Swaps);
        Assert.Null(cp.ChangePercent.TotalSeconds); // no measured foreground fragments is not a measured zero
        Assert.Null(cp.ChangePercent.MedianSeconds);
        Assert.Null(cp.Metrics.TotalSeconds);
    }

    [Fact]
    public async Task AllTimeKeepsFullTotalsAndComparesTwoCompletedThirtyDayWarsawWindows()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-03-30T10:00:00Z");
        var end = At("2026-03-29T22:00:00Z"); // Warsaw 30 March midnight, not noon or UTC midnight
        var mid = At("2026-02-27T23:00:00Z"); // Warsaw 28 February midnight
        var previous = mid.AddDays(-30);
        await Floor(db, mid.AddDays(1));
        db.WorkflowLogEntries.AddRange(Log(previous.AddTicks(-1)), Log(previous), Log(mid),
            Log(mid.AddDays(1)), Log(end), Log(end.AddHours(2)), Log(now));
        await db.SaveChangesAsync();

        var report = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("all", null, null, false, default);
        var cp = report.Comparison!;
        Assert.Equal(6L, report.Metrics.Visits);
        Assert.Null(report.FromUtc);
        Assert.Null(report.PreviousFromUtc);
        Assert.Null(report.ChangePercent.Visits);
        Assert.Equal((mid, end, previous, mid), (cp.FromUtc, cp.ToUtc, cp.PreviousFromUtc, cp.PreviousToUtc));
        Assert.Equal(2L, cp.Metrics.Visits);
        Assert.Equal(100d, cp.ChangePercent.Visits);
        Assert.Equal("recorded", cp.Quality.Visits);

        var pdf = new AppActivityPdfRenderer().Render(report, "uk");
        using var rendered = PdfReader.Open(new MemoryStream(pdf, writable: false), PdfDocumentOpenMode.Import);
        Assert.Equal(3, rendered.PageCount); // whole history, explicit recent comparison, timeline
        Assert.Equal("GF \u00b7 Активність у застосунку", rendered.Info.Title);
    }

    [Fact]
    public async Task ShorterPreviousMonthUsesEqualLocalDaysWithoutChangingHeadlineOrOverlapping()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = At("2026-03-30T10:00:00Z");
        var start = At("2026-02-28T23:00:00Z");
        var matchedEnd = At("2026-03-28T23:00:00Z");
        var previous = At("2026-01-31T23:00:00Z");
        await Floor(db, previous.AddDays(-2));
        db.WorkflowLogEntries.AddRange(Log(previous), Log(start), Log(start.AddHours(4)), Log(matchedEnd), Log(now.AddTicks(-1)));
        await db.SaveChangesAsync();

        var report = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("month", null, null, false, default);
        Assert.Equal(now, report.ToUtc);
        Assert.Equal(4L, report.Metrics.Visits);
        Assert.Null(report.ChangePercent.Visits);
        var cp = report.Comparison!;
        Assert.Equal((start, matchedEnd, previous, start), (cp.FromUtc, cp.ToUtc, cp.PreviousFromUtc, cp.PreviousToUtc));
        Assert.Equal(2L, cp.Metrics.Visits);
        Assert.Equal(100d, cp.ChangePercent.Visits);
        Assert.Equal("complete", cp.Quality.Visits);
    }

    [Theory]
    [InlineData("2028-02-29T12:00:00Z", "2027-12-31T23:00:00Z", "2026-12-31T23:00:00Z", "2027-03-01T12:00:00Z", "2028-02-29T12:00:00Z", 2)]
    [InlineData("2028-12-31T12:00:00Z", "2027-12-31T23:00:00Z", "2026-12-31T23:00:00Z", "2027-12-31T23:00:00Z", "2028-12-30T23:00:00Z", 12)]
    [InlineData("2026-04-04T10:00:00Z", "2025-12-31T23:00:00Z", "2024-12-31T23:00:00Z", "2025-04-04T10:00:00Z", "2026-04-04T10:00:00Z", 4)]
    public async Task YearUsesMonthlyWarsawBucketsAndMatchesElapsedOrdinalDaysAcrossLeapYears(
        string stamp, string start, string prev, string prevEnd, string comparisonEnd, int months)
    {
        var now = At(stamp);
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        db.WorkflowLogEntries.Add(Log(now.AddHours(-1))); // intentionally no previous-year observations
        await db.SaveChangesAsync();
        var report = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("year", null, null, false, default);
        Assert.Equal(At(start), report.FromUtc);
        Assert.Equal(now, report.ToUtc);
        Assert.Equal(months, report.Series.Count);
        Assert.Equal((At(start), At(comparisonEnd), At(prev), At(prevEnd)),
            (report.Comparison!.FromUtc, report.Comparison.ToUtc, report.Comparison.PreviousFromUtc, report.Comparison.PreviousToUtc));
        Assert.Null(report.Comparison.ChangePercent.Visits);
        Assert.Null(report.Comparison.Quality.Visits);
    }

    [Fact]
    public async Task SpringGapUsesTheLastComparableClockMinuteForBothPeriods()
    {
        var now = At("2026-03-30T00:30:00Z"); // 02:30 after Sunday spring-forward; Sunday 02:30 did not exist
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        await Floor(db, now.AddDays(-3));
        db.WorkflowLogEntries.AddRange(Log(At("2026-03-28T23:01:00Z")), Log(At("2026-03-29T22:01:00Z")));
        await db.SaveChangesAsync();
        var report = await new AppActivitySummaryService(db, new Clock(now)).ReadAsync("day", null, null, false, default);
        var cp = report.Comparison!;
        Assert.Equal(now, report.ToUtc);
        Assert.Equal(At("2026-03-29T23:59:00Z"), cp.ToUtc);
        Assert.Equal(At("2026-03-29T00:59:00Z"), cp.PreviousToUtc);
        Assert.Equal(cp.ToUtc - cp.FromUtc, cp.PreviousToUtc - cp.PreviousFromUtc);
        Assert.Equal(0, cp.ChangePercent.Visits);
        Assert.Equal("complete", cp.Quality.Visits);
    }
}
