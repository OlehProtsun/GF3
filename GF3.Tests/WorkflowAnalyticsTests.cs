using System.ComponentModel.DataAnnotations;
using System.Net;
using System.Net.Http.Json;
using System.Security.Claims;
using DataAccessLayer.Models;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using WebApi.Auth;
using WebApi.Controllers;
using WebApi.Contracts.WorkflowLogs;
using WebApi.Realtime;
using WebApi.Services;

namespace GF3.Tests;

public sealed class WorkflowAnalyticsTests
{
    [Theory]
    [InlineData("2026-03-29T21:59:00Z", "2026-03-28T23:00:00Z", 23)]
    [InlineData("2026-10-25T22:59:00Z", "2026-10-24T22:00:00Z", 25)]
    public async Task WarsawDaysKeepRealDstHoursAndHalfOpenBoundaries(string now, string start, int hours)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var clock = new TestClock(DateTimeOffset.Parse(now));
        var analytics = new WorkflowAnalyticsService(db, clock, new WorkflowLogService(db, new RecordingRealtimeNotifier()),
            new RecordingRealtimeNotifier());
        var boundary = DateTimeOffset.Parse(start);
        db.WorkflowLogEntries.AddRange(
            Log(boundary.AddTicks(-1), "Opened platform", 11),
            Log(boundary, "Opened platform", 11),
            Log(boundary.AddHours(1), "Opened platform via PWA", 12),
            Log(clock.GetUtcNow(), "Opened platform", 12));
        await db.SaveChangesAsync();

        var day = await analytics.ReadAsync("day", default);
        Assert.Equal("Europe/Warsaw", day.TimeZone);
        Assert.Equal(boundary, day.FromUtc);
        Assert.Equal(clock.GetUtcNow(), day.ToUtc);
        Assert.Equal(2, day.TotalVisits);
        Assert.Equal(hours, day.VisitsSeries.Count);
        Assert.Equal(2, day.VisitsSeries.Sum(point => point.Visits));
        Assert.Equal(boundary, day.VisitsSeries[0].FromUtc);
        Assert.Equal(boundary.AddHours(1), day.VisitsSeries[1].FromUtc);
    }

    [Fact]
    public async Task VisitRankingUsesIdentityAndLatestNameAndDoesNotCountLoginOrOnline()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var clock = new TestClock(DateTimeOffset.Parse("2026-12-17T15:00:00Z"));
        var analytics = new WorkflowAnalyticsService(db, clock, new WorkflowLogService(db, new RecordingRealtimeNotifier()),
            new RecordingRealtimeNotifier());
        var at = clock.GetUtcNow().AddHours(-1);
        db.WorkflowLogEntries.AddRange(
            Log(at.AddDays(-40), "Online", 59), Log(at.AddDays(-5), "Logged in.", 59),
            Log(at.AddMinutes(-20), "Opened platform via browser", 1, "Previous name"),
            Log(at, "Opened platform", 1, "Same name"), Log(at, "Opened platform", 2, "Same name"),
            Log(at, "Opened platform", null, "Schedule lead", 5),
            Log(at, "Opened platform", null, "Schedule lead", 6),
            Log(at, "Opened platform via PWA", null, "Legacy manager"));
        await db.SaveChangesAsync();

        var week = await analytics.ReadAsync("week", default);
        Assert.Equal(DateTimeOffset.Parse("2026-12-13T23:00:00Z"), week.FromUtc);
        Assert.Equal(DateTimeOffset.Parse("2026-11-30T23:00:00Z"), (await analytics.ReadAsync("month", default)).FromUtc);
        var all = await analytics.ReadAsync("all", default);
        Assert.Null(all.FromUtc);
        Assert.Equal(at.AddMinutes(-20), all.RecordedDataFromUtc);
        Assert.Equal(6, all.TotalVisits);
        Assert.Equal(5, all.People.Count);
        Assert.Equal(("employee:1", "Same name", 2L), (all.People[0].ActorKey, all.People[0].ActorName, all.People[0].Visits));
        Assert.Equal(2, all.People.Count(x => x.ActorName == "Schedule lead"));
        Assert.Contains(all.People, x => x.ActorKey == "manager:legacy:legacy manager");
        Assert.All(all.People, person => Assert.NotEqual("employee:59", person.ActorKey));
    }

    [Fact]
    public async Task EmptyVisitCoverageAndExactWorkflowBucketsAreIndependent()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var clock = new TestClock(DateTimeOffset.Parse("2026-12-17T15:00:00Z"));
        var analytics = new WorkflowAnalyticsService(db, clock, new WorkflowLogService(db, new RecordingRealtimeNotifier()),
            new RecordingRealtimeNotifier());
        var empty = await analytics.ReadAsync("all", default);
        Assert.Empty(empty.VisitsSeries);
        Assert.Null(empty.RecordedDataFromUtc);
        Assert.Null(empty.Sessions.MedianSeconds);
        Assert.Null(empty.Sessions.CoverageFromUtc);
        Assert.Equal(0, empty.Sessions.MeasuredCount);
        var at = clock.GetUtcNow().AddMinutes(-1);
        foreach (var action in new[] {
            "Published a shift swap from schedule ABC.", "Accepted exchange #3: A to B.",
            "Accepted an open shift from schedule A", "Requested a shift correction in schedule A",
            "Submitted vacation request A", "Updated availability for A",
            "Updated regulation with a title about a shift swap", "Online", "Logged in."
        })
            db.WorkflowLogEntries.Add(Log(at, action, 1));
        await db.SaveChangesAsync();

        var all = await analytics.ReadAsync("all", default);
        Assert.Null(all.RecordedDataFromUtc);
        Assert.Equal(0, all.TotalVisits);
        Assert.Equal(2, all.WorkflowCounts.Swaps);
        Assert.Equal(1, all.WorkflowCounts.ManualShifts);
        Assert.Equal(1, all.WorkflowCounts.Corrections);
        Assert.Equal(1, all.WorkflowCounts.Vacations);
        Assert.Equal(1, all.WorkflowCounts.Availability);
        Assert.Equal(1, all.WorkflowCounts.Other);
    }

    [Fact]
    public async Task VisitWriterSeparatesRolesAndDeduplicatesNearSimultaneousAuthenticatedOpens()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var one = database.CreateContext();
        await using var two = database.CreateContext();
        var clock = new TestClock(DateTimeOffset.Parse("2026-12-17T15:00:00Z"));
        var n1 = new RecordingRealtimeNotifier();
        var n2 = new RecordingRealtimeNotifier();
        var first = new WorkflowAnalyticsService(one, clock, new WorkflowLogService(one, n1), n1);
        var second = new WorkflowAnalyticsService(two, clock, new WorkflowLogService(two, n2), n2);
        var employee = User(AuthRoles.Employee, 17);
        await Task.WhenAll(first.RecordVisitAsync(employee, "browser", default), second.RecordVisitAsync(employee, "pwa", default));
        await second.RecordVisitAsync(User(AuthRoles.Manager, 17, ManagerWorkspaceModes.Phone), "pwa", default);
        await second.RecordVisitAsync(User(AuthRoles.Manager, 21, ManagerWorkspaceModes.Choose), "browser", default);
        await first.RecordVisitAsync(new ClaimsPrincipal(new ClaimsIdentity()), "browser", default);
        clock.Advance(6);
        await first.RecordVisitAsync(employee, "unexpected value", default);
        clock.Advance(1); // The API is intentionally half-open at the observation time.
        var count = await first.ReadAsync("all", default);
        Assert.Equal(3, count.TotalVisits);
        Assert.Equal(("employee:17", 2L), (count.People[0].ActorKey, count.People[0].Visits));
        Assert.Equal("manager:17", count.People[1].ActorKey);
        Assert.Contains(await one.WorkflowLogEntries.AsNoTracking().ToListAsync(), row => row.ActorManagerId == 17 && row.LaunchMode == "pwa");
        Assert.Contains(await one.WorkflowLogEntries.AsNoTracking().ToListAsync(), row => row.ActorEmployeeId == 17 && row.LaunchMode == null);
    }

    [Fact]
    public async Task SessionMedianUsesOnlyClosedMeasuredFragmentsAndMergesTabsAcrossReconnects()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var one = database.CreateContext();
        await using var two = database.CreateContext();
        var clock = new TestClock(DateTimeOffset.Parse("2026-12-17T15:00:00Z"));
        var initial = clock.GetUtcNow();
        var notifier = new RecordingRealtimeNotifier();
        var first = new WorkflowAnalyticsService(one, clock, new WorkflowLogService(one, notifier), notifier);
        var second = new WorkflowAnalyticsService(two, clock, new WorkflowLogService(two, notifier), notifier);
        var worker = User(AuthRoles.Employee, 1);

        await Task.WhenAll(first.RecordForegroundAsync(worker, default), second.RecordForegroundAsync(worker, default));
        Assert.Equal(1, await one.ForegroundActivitySessions.CountAsync());
        clock.Advance(5);
        Assert.Equal(0, await second.RecordForegroundAsync(worker, default));
        clock.Advance(25);
        await first.RecordForegroundAsync(worker, default);
        await second.RecordForegroundAsync(User(AuthRoles.Manager, 1), default);
        clock.Advance(30);
        await second.RecordForegroundAsync(worker, default);
        await first.RecordForegroundAsync(User(AuthRoles.Manager, 1), default);
        await second.RecordForegroundAsync(User(AuthRoles.Employee, 2), default);

        var open = await first.ReadAsync("all", default);
        Assert.Equal(initial, open.Sessions.CoverageFromUtc);
        Assert.Null(open.Sessions.MedianSeconds);
        Assert.Equal(0, open.Sessions.MeasuredCount);
        clock.Advance(46);
        await second.RecordForegroundAsync(worker, default);

        var measured = await first.ReadAsync("all", default);
        Assert.Equal(0, measured.TotalVisits); // A sampled session is not an app open.
        Assert.Equal(2, measured.Sessions.MeasuredCount); // 60 s and 30 s; isolated pulses have no duration.
        Assert.Equal(45d, measured.Sessions.MedianSeconds);
        Assert.Equal(4, await one.ForegroundActivitySessions.CountAsync());
    }

    [Fact]
    public async Task DisablingAndChangingAudienceStopsCollectionAndDeletingHistoryRemovesItsSamples()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var clock = new TestClock(DateTimeOffset.Parse("2026-12-17T15:00:00Z"));
        var notifier = new RecordingRealtimeNotifier();
        var logs = new WorkflowLogService(db, notifier, timeProvider: clock);
        var analytics = new WorkflowAnalyticsService(db, clock, logs, notifier);
        var employee = User(AuthRoles.Employee, 1);
        var manager = User(AuthRoles.Manager, 1);
        var from = clock.GetUtcNow();
        await analytics.RecordVisitAsync(employee, "browser", default);
        await analytics.RecordForegroundAsync(employee, default);
        clock.Advance(30);
        await analytics.RecordForegroundAsync(employee, default);

        await logs.UpdateSettingsAsync(false, WorkflowLogSettingsModel.AllAudience);
        await analytics.RecordVisitAsync(manager, "pwa", default);
        Assert.Equal(0, await analytics.RecordForegroundAsync(employee, default));
        Assert.True((await db.ForegroundActivitySessions.SingleAsync()).IsClosed);
        await logs.UpdateSettingsAsync(true, WorkflowLogSettingsModel.ManagersAudience);
        await analytics.RecordVisitAsync(employee, "browser", default);
        Assert.Equal(0, await analytics.RecordForegroundAsync(employee, default));
        await analytics.RecordVisitAsync(manager, "pwa", default);
        await analytics.RecordForegroundAsync(manager, default);
        clock.Advance(30);
        await analytics.RecordForegroundAsync(manager, default);

        var selected = await analytics.ReadAsync("all", default);
        Assert.Equal(2, selected.TotalVisits);
        Assert.Equal("managers", selected.LoggingAudience);
        Assert.Equal(1, selected.Sessions.MeasuredCount);
        Assert.Equal(30d, selected.Sessions.MedianSeconds);
        // Even a partial overlap deletes an indivisible duration observation.
        Assert.Equal(0, await logs.DeleteRangeAsync(from.AddSeconds(4), from.AddSeconds(10)));
        Assert.Single(await db.ForegroundActivitySessions.AsNoTracking().ToListAsync());
        Assert.Null((await analytics.ReadAsync("all", default)).Sessions.MedianSeconds);
        Assert.Equal(2, await logs.DeleteAllAsync());
        var deleted = await analytics.ReadAsync("all", default);
        Assert.Empty(deleted.People);
        Assert.Null(deleted.RecordedDataFromUtc);
        Assert.Null(deleted.Sessions.CoverageFromUtc);
    }

    [Fact]
    public async Task HttpAnalyticsUsesRealWorkspaceAuthorizationAndDoesNotCacheNamedHistory()
    {
        await using var host = await ManagerWorkspaceTestHost.CreateAsync();
        const string endpoint = "/api/workflow-logs/analytics?period=all";
        using (var anonymous = await host.Client.GetAsync(endpoint))
            Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);

        await host.Login("employee");
        using (var employee = await host.Client.GetAsync(endpoint))
            Assert.Equal(HttpStatusCode.Forbidden, employee.StatusCode);
        await host.Login("manager");
        await host.Exchange(ManagerWorkspaceModes.Pc);
        using (var manager = await host.Client.GetAsync(endpoint))
            Assert.Equal(HttpStatusCode.Forbidden, manager.StatusCode);

        await using var db = host.Database.CreateContext();
        db.WorkflowLogEntries.Add(Log(DateTimeOffset.UtcNow.AddMinutes(-1), "Opened platform via PWA", 1, "Synthetic employee"));
        await db.SaveChangesAsync();

        await host.Login("system");
        using (var workspaceUnselected = await host.Client.GetAsync(endpoint))
            Assert.Equal(HttpStatusCode.Forbidden, workspaceUnselected.StatusCode);
        await host.Exchange(ManagerWorkspaceModes.Pc);
        using (var allowed = await host.Client.GetAsync(endpoint))
        {
            allowed.EnsureSuccessStatusCode();
            Assert.True(allowed.Headers.CacheControl?.NoStore == true);
            var data = (await allowed.Content.ReadFromJsonAsync<WorkflowAnalyticsDto>())!;
            Assert.Equal(1, data.TotalVisits);
            Assert.Equal("Synthetic employee", Assert.Single(data.People).ActorName);
            Assert.Null(data.Sessions.MedianSeconds);
        }
        using var invalid = await host.Client.GetAsync("/api/workflow-logs/analytics?period=year");
        Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
    }

    [Fact]
    public void QueryUsesTheSystemManagerPolicyAndOnlyAcceptsNamedPeriods()
    {
        var controller = typeof(WorkflowAnalyticsController);
        Assert.Equal(AuthPolicies.SystemManager, controller.GetCustomAttributes(typeof(AuthorizeAttribute), false)
            .Cast<AuthorizeAttribute>().Single().Policy);
        var query = controller.GetMethod(nameof(WorkflowAnalyticsController.Get))!.GetParameters().Single(p => p.Name == "period");
        Assert.NotEmpty(query.GetCustomAttributes(typeof(FromQueryAttribute), false));
        var validator = query.GetCustomAttributes(typeof(RegularExpressionAttribute), false).Cast<RegularExpressionAttribute>().Single();
        Assert.All(new[] { "day", "week", "month", "all" }, period => Assert.True(validator.IsValid(period)));
        Assert.False(validator.IsValid("year"));
    }

    private static WorkflowLogEntryModel Log(DateTimeOffset at, string action, int? employeeId,
        string name = "Worker", int? managerId = null) => new()
    {
        OccurredAtUtc = at, ActorEmployeeId = employeeId, ActorManagerId = managerId,
        ActorRole = employeeId.HasValue ? AuthRoles.Employee : AuthRoles.Manager, ActorName = name, Action = action,
    };

    private static ClaimsPrincipal User(string role, int id, string? mode = null)
    {
        var claims = new List<Claim>
        {
            new(ClaimTypes.Role, role), new("display_name", "Name"),
            new(role == AuthRoles.Employee ? "employee_id" : "manager_id", id.ToString(System.Globalization.CultureInfo.InvariantCulture)),
        };
        if (mode is not null) claims.Add(new(ManagerWorkspaceModes.ClaimType, mode));
        return new(new ClaimsIdentity(claims, "test"));
    }

    private sealed class RecordingRealtimeNotifier : IRealtimeNotifier
    {
        public Task NotifyScheduleChangedAsync(int containerId, int graphId, string reason) => Task.CompletedTask;
        public Task NotifyManagerDataChangedAsync(string resourceType, string? resourceId, string reason,
            int? containerId = null, int? graphId = null) => Task.CompletedTask;
        public Task NotifyShiftSwapsChangedAsync(int? containerId, int? graphId, int? scheduleId, string reason,
            int? shiftSwapId = null) => Task.CompletedTask;
        public Task NotifyWorkflowLogCreatedAsync(WorkflowLogEntryModel entry) => Task.CompletedTask;
        public Task NotifyScheduleEditLockChangedAsync(ScheduleEditLockState state) => Task.CompletedTask;
        public Task NotifyManagerEditLockChangedAsync(ManagerEditLockState state) => Task.CompletedTask;
    }

    private sealed class TestClock(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
        public void Advance(int seconds) => now = now.AddSeconds(seconds);
    }
}
