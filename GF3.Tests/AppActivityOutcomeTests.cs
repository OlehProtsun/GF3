using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.ShiftCorrections;
using WebApi.Contracts.ShiftSwaps;
using WebApi.Controllers;
using WebApi.Realtime;
using WebApi.Services;

namespace GF3.Tests;

public sealed class AppActivityOutcomeTests
{
    private sealed class Clock(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task ActualSwapProducersCountAnOfferAndDecisionOnce(bool exchange)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var scenario = new ShiftSwapScenario(Kind: exchange ? SwapKind.Exchange : SwapKind.Give, Scope: SwapScope.Private);
        var f = await ShiftSwapScenarioFactory.SeedAsync(db, scenario);
        var notifier = new NoopRealtimeNotifier();
        var logs = new WorkflowLogService(db, notifier);
        await logs.UpdateSettingsAsync(true, WorkflowLogSettingsModel.AllAudience);
        EmployeeShiftSwapsController Employee(int id) => new(db, new ManagerEditLockService(), logs, notifier,
            new ScheduleVersionCommitService(db)) { ControllerContext = ShiftSwapScenarioFactory.EmployeeController(db, id).ControllerContext };
        var giver = Employee(f.Owner); var receiver = Employee(f.Target);
        async Task<int> Offer(bool isPublic = false) => Assert.IsType<ShiftSwapDto>(Assert.IsType<CreatedAtActionResult>(
            (await giver.Create(ShiftSwapScenarioFactory.Request(f, isPublic ? scenario with { Scope = SwapScope.Public } : scenario), default)).Result).Value).Id;
        Assert.IsType<OkObjectResult>((await receiver.Reject(await Offer(), default)).Result);
        Assert.IsType<OkObjectResult>((await giver.Cancel(await Offer(), default)).Result);
        Assert.IsType<OkObjectResult>((await receiver.Accept(await Offer(isPublic: !exchange), default)).Result);
        var report = await new AppActivitySummaryService(db, new Clock(DateTimeOffset.UtcNow.AddSeconds(1)))
            .ReadAsync("all", null, null, false, default);
        Assert.Equal(3, report.Metrics.SwapPublished);
        Assert.Equal(1, report.Metrics.SwapAccepted);
        Assert.Equal(2, report.Metrics.SwapRejectedOrCancelled);
        Assert.Equal(6, report.Metrics.Swaps);
        Assert.Equal(6, report.Series.Sum(x => x.Swaps));
    }

    [Fact]
    public async Task ActualCorrectionProducersCountApprovalsManagerRejectionsAndEmployeeWithdrawalsNotRequests()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var f = await ShiftCorrectionControllerTests.SeedAsync(db);
        var notifier = new NoopRealtimeNotifier();
        var logs = new WorkflowLogService(db, notifier);
        await logs.UpdateSettingsAsync(true, WorkflowLogSettingsModel.AllAudience);
        var employee = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), logs, notifier)
        { ControllerContext = ShiftCorrectionControllerTests.EmployeeController(db, f).ControllerContext };
        var manager = new ManagerShiftCorrectionsController(db, logs, notifier)
        { ControllerContext = ShiftCorrectionControllerTests.ManagerController(db, f).ControllerContext };
        async Task<int> Request(int day) => Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>(
            (await employee.Create(new() { ScheduleId = f.ScheduleId, DayOfMonth = day, RequestedFromTime = "08:00",
                RequestedToTime = "12:00" }, default)).Result).Value).Id;
        Assert.IsType<OkObjectResult>((await employee.Cancel(await Request(13), default)).Result);
        Assert.IsType<OkObjectResult>((await manager.Reject(f.ContainerId, f.ScheduleId, await Request(14), default)).Result);
        Assert.IsType<OkObjectResult>((await manager.Approve(f.ContainerId, f.ScheduleId, await Request(15), new(), default)).Result);
        await Request(16); // still pending
        var report = await new AppActivitySummaryService(db, new Clock(DateTimeOffset.UtcNow.AddSeconds(1)))
            .ReadAsync("all", null, null, false, default);
        Assert.Equal(1, report.Metrics.CorrectionAccepted);
        Assert.Equal(2, report.Metrics.CorrectionRejectedOrCancelled);
        Assert.Equal(7, report.Metrics.Corrections);
        Assert.Equal(7, report.Series.Sum(x => x.Corrections));
    }

    [Fact]
    public async Task FilteredObservationsRespectTimeRoleCoverageAndExcludeManualShiftsManagerHistoryAndSystemExpiry()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var now = new DateTimeOffset(2026, 12, 18, 12, 0, 0, TimeSpan.Zero);
        var floor = now.AddHours(-13); // Warsaw midnight, 23:00Z on the previous UTC date
        var report = new AppActivitySummaryService(db, new Clock(now));
        async Task Cover(long? from) => await db.Database.ExecuteSqlInterpolatedAsync(
            $"UPDATE schedule_modification_coverage SET workflow_complete_from_unix = {from} WHERE id = 1");
        await Cover(null);
        void At(DateTimeOffset t, string role, string action) => db.WorkflowLogEntries.Add(
            new WorkflowLogEntryModel { OccurredAtUtc = t, ActorRole = role, ActorName = "Sample", Action = action });
        At(floor, "employee", "Published a shift swap from schedule \"S\" at shop for 2026-12-19, 08:00-17:00; offered to all eligible employees.");
        At(now, "employee", "Rejected private shift swap #3 from schedule \"S\" (#12).");
        At(floor.AddTicks(-1), "employee", "Cancelled the shift swap from schedule \"S\".");
        At(floor, "system", "Cancelled the shift swap from schedule \"S\". Swap #3. Reason: overdue_auto_cancel.");
        At(floor, "manager", "Cancelled the shift swap in schedule \"S\" for 2026-12-19, 09:00-17:00.");
        At(floor, "manager", "Deleted an accepted shift swap record from schedule \"S\".");
        At(floor, "employee", "Accepted an open shift from schedule \"S\" for 2026-12-19, 09:00-17:00.");
        At(floor, "manager", "contract-approval-approved: contract approval #19 (claim).");
        At(floor, "employee", "Requested a shift correction in schedule \"S\" for 2026-12-19: new shift.");
        await db.SaveChangesAsync();

        var partial = await report.ReadAsync("day", null, null, false, default);
        Assert.Equal(1, partial.Metrics.SwapPublished);
        Assert.Null(partial.Metrics.SwapAccepted);
        Assert.Null(partial.Metrics.SwapRejectedOrCancelled);
        Assert.Null(partial.Metrics.CorrectionAccepted);
        Assert.Null(partial.Metrics.CorrectionRejectedOrCancelled);
        Assert.Equal(3, partial.Metrics.Swaps);
        Assert.Equal(1, partial.Metrics.Corrections);

        await Cover(floor.AddDays(-2).ToUnixTimeSeconds());
        var complete = await report.ReadAsync("day", null, null, false, default);
        Assert.Equal(0, complete.Metrics.SwapAccepted);
        Assert.Equal(0, complete.Metrics.SwapRejectedOrCancelled);
        Assert.Equal(0, complete.Metrics.CorrectionAccepted);
        Assert.Equal(0, complete.Metrics.CorrectionRejectedOrCancelled);
        Assert.Equal(complete.Metrics, complete.Comparison!.Metrics);
    }
}
