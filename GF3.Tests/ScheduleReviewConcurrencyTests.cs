using System.Security.Claims;
using System.Reflection;
using BusinessLogicLayer.Common;
using BusinessLogicLayer.Services;
using DataAccessLayer.Models;
using DataAccessLayer.Models.Enums;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using WebApi.Auth;
using WebApi.Contracts.ShiftCorrections;
using WebApi.Controllers;
using WebApi.Realtime;
using WebApi.Services;
using WebApi.ShiftSwaps;

namespace GF3.Tests;

public sealed class ScheduleReviewConcurrencyTests
{
    [Fact]
    public void ReturnGraphConflictIsAtomicAndSameManagerHoldersAreIndependent()
    {
        var locks = new ManagerEditLockService();
        var source = ManagerEditLockTargets.Schedule(1, 10);
        var returned = ManagerEditLockTargets.Schedule(2, 20);
        locks.SetLocks("return-editor", 20, "Return manager", [returned]);

        var conflict = locks.TryAcquireReview("review", 10, "Reviewer", [source, returned, source], out var changes);
        Assert.Equal(20, conflict?.LockedByManagerId);
        Assert.Empty(changes);
        Assert.False(locks.GetLockState(source)?.IsLocked);
        Assert.Empty(locks.ReleaseConnection("review"));

        locks.SetLocks("source-editor", 20, "Return manager", [source]);
        Assert.Null(locks.TryAcquireReview("review", 20, "Return manager", [source, returned], out changes));
        Assert.Empty(changes);
        locks.ReleaseConnection("source-editor");
        Assert.True(locks.GetLockState(source)?.IsLocked);
        Assert.Single(locks.ReleaseConnection("review"));
        Assert.False(locks.GetLockState(source)?.IsLocked);
        Assert.True(locks.GetLockState(returned)?.IsLocked);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RawExchangeReviewFailsAtomicallyWhenOnlyReturnGraphIsHeld(bool approve)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await ShiftSwapScenarioFactory.SeedAsync(db, new(ScheduleRelation: ScheduleRelation.DifferentContainer));
        var schedule = await db.Schedules.SingleAsync(graph => graph.Id == fixture.SourceSchedule);
        var approval = new ContractShiftApprovalRequestModel
        {
            EmployeeId = fixture.Target, ScheduleId = schedule.Id, ScheduleSlotId = fixture.SourceSlot,
            OriginalDayOfMonth = 1, OriginalFromTime = "09:00", OriginalToTime = "17:00",
            FromTime = "09:00", ToTime = "17:00", ShopId = schedule.ShopId, Year = schedule.Year, Month = schedule.Month,
            ReturnScheduleId = fixture.ReturnSchedule, ReturnScheduleSlotId = fixture.ReturnSlot,
            ReturnFromTime = "09:00", ReturnToTime = "17:00", RequestKind = "exchange", CreatedAtUtc = DateTimeOffset.UtcNow,
        };
        db.Add(approval);
        await db.SaveChangesAsync();
        var locks = new ManagerEditLockService();
        locks.SetLocks("return-edits", 2, "Return manager", [ManagerEditLockTargets.Schedule(fixture.OtherContainer, fixture.ReturnSchedule)]);
        var logs = new NoopWorkflowLogService();
        var notifier = new NoopRealtimeNotifier();
        var policy = new EmploymentContractPolicyService(db);
        var execution = new ShiftSwapExecutionService(db, locks, logs, notifier, new ScheduleVersionCommitService(db), policy);
        var manager = new ManagerContractShiftApprovalsController(new(db, execution, policy, logs, notifier), locks, notifier);
        SignIn(manager, AuthRoles.Manager, "manager_id", 1);
        var result = approve ? await manager.Approve(fixture.Container, fixture.SourceSchedule, approval.Id, default)
            : await manager.Reject(fixture.Container, fixture.SourceSchedule, approval.Id, default);
        Assert.Equal("edit_lock_conflict", Assert.IsType<ProblemDetails>(Assert.IsType<ConflictObjectResult>(result.Result).Value).Type);
        Assert.Equal(fixture.ReturnSchedule, Assert.Single(locks.GetActiveLocks()).GraphId);
        await using var persisted = database.CreateContext();
        Assert.Equal("pending", (await persisted.ContractShiftApprovalRequests.SingleAsync()).Status);
        Assert.Empty(await persisted.ScheduleVersions.ToListAsync());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task SimultaneousDecisionsFromTheSameManagerCommitOnce(bool bothApprove)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var seed = database.CreateContext();
        var fixture = await ShiftCorrectionControllerTests.SeedAsync(seed);
        var locks = new ManagerEditLockService();
        var creator = new EmployeeShiftCorrectionsController(seed, locks, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SignIn(creator, AuthRoles.Employee, "employee_id", fixture.EmployeeId);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await creator.Create(new()
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, default)).Result).Value);
        var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var first = ReviewAsync(true);
        var second = ReviewAsync(bothApprove);
        start.SetResult();
        var winner = Assert.Single((await Task.WhenAll(first, second)).OfType<ShiftCorrectionRequestDto>());
        await using var persisted = database.CreateContext();
        Assert.Equal(winner.Status, (await persisted.ShiftCorrectionRequests.SingleAsync()).Status.ToString().ToLowerInvariant());
        Assert.Equal(winner.Status == "approved" ? 1 : 0, await persisted.ScheduleVersions.CountAsync());
        Assert.Equal(winner.Status == "approved" ? "12:30" : "12:00",
            (await persisted.ScheduleSlots.SingleAsync(x => x.Id == fixture.MorningSlotId)).ToTime);
        Assert.Empty(locks.GetActiveLocks());

        async Task<ShiftCorrectionRequestDto?> ReviewAsync(bool approve)
        {
            await start.Task;
            await using var db = database.CreateContext();
            var manager = new ManagerShiftCorrectionsController(db, new NoopWorkflowLogService(), new NoopRealtimeNotifier(), locks);
            SignIn(manager, AuthRoles.Manager, "manager_id", fixture.ManagerId);
            try
            {
                var result = approve ? await manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default)
                    : await manager.Reject(fixture.ContainerId, fixture.ScheduleId, created.Id, default);
                return (result.Result as OkObjectResult)?.Value as ShiftCorrectionRequestDto;
            }
            catch (ValidationException error) when (error.Message == "Only pending shift corrections can be reviewed.")
            {
                return null;
            }
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RawReviewHoldBlocksEmployeeWritesAndCancelRaceHasOneWinner(bool cancelFirst)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var createDb = database.CreateContext();
        var fixture = await ShiftCorrectionControllerTests.SeedAsync(createDb);
        var locks = new ManagerEditLockService();
        var creator = new EmployeeShiftCorrectionsController(createDb, locks, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SignIn(creator, AuthRoles.Employee, "employee_id", fixture.EmployeeId);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await creator.Create(new()
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, default)).Result).Value);

        var notifier = DispatchProxy.Create<IRealtimeNotifier, PausedLockNotifier>();
        var pause = (PausedLockNotifier)(object)notifier;
        await using var managerDb = database.CreateContext();
        var manager = new ManagerShiftCorrectionsController(managerDb, new WorkflowLogService(managerDb, notifier), notifier, locks);
        SignIn(manager, AuthRoles.Manager, "manager_id", fixture.ManagerId);
        var review = manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default);

        await using var employeeDb = database.CreateContext();
        var employee = new EmployeeShiftCorrectionsController(employeeDb, locks, new WorkflowLogService(employeeDb, notifier), notifier);
        SignIn(employee, AuthRoles.Employee, "employee_id", fixture.EmployeeId);
        try
        {
            await pause.Acquired.Task.WaitAsync(TimeSpan.FromSeconds(10));
            var target = ManagerEditLockTargets.Schedule(fixture.ContainerId, fixture.ScheduleId);
            locks.SetLocks("review-tab", fixture.ManagerId, "Reviewer", [target]);
            locks.ReleaseConnection("review-tab");
            Assert.False(review.IsCompleted);
            Assert.Equal(fixture.ManagerId, locks.GetLockState(target)?.LockedByManagerId);
            Assert.IsType<ConflictObjectResult>((await employee.Create(new()
            {
                ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.AfternoonSlotId,
                RequestedFromTime = "15:00", RequestedToTime = "19:30",
            }, default)).Result);
            if (cancelFirst) Assert.IsType<OkObjectResult>((await employee.Cancel(created.Id, default)).Result);
        }
        finally
        {
            pause.Continue.TrySetResult();
        }

        var reviewed = await review;
        if (cancelFirst) Assert.IsType<ConflictObjectResult>(reviewed.Result);
        else
        {
            Assert.IsType<OkObjectResult>(reviewed.Result);
            Assert.IsType<ConflictObjectResult>((await employee.Cancel(created.Id, default)).Result);
        }

        await using var persisted = database.CreateContext();
        Assert.Equal(cancelFirst ? ShiftCorrectionStatus.Cancelled : ShiftCorrectionStatus.Approved,
            (await persisted.ShiftCorrectionRequests.SingleAsync()).Status);
        Assert.Equal(cancelFirst ? "12:00" : "12:30", (await persisted.ScheduleSlots.SingleAsync(x => x.Id == fixture.MorningSlotId)).ToTime);
        Assert.Equal(cancelFirst ? 0 : 1, await persisted.ScheduleVersions.CountAsync());
        var workflow = Assert.Single(await persisted.WorkflowLogEntries.ToListAsync());
        Assert.StartsWith(cancelFirst ? "Cancelled shift correction" : "Approved ", workflow.Action);
        Assert.Empty(locks.GetActiveLocks());
    }

    private static void SignIn(ControllerBase controller, string role, string claim, int id)
    {
        controller.ControllerContext = new ControllerContext
        {
            HttpContext = new DefaultHttpContext
            {
                User = new ClaimsPrincipal(new ClaimsIdentity(
                    [new Claim(ClaimTypes.Role, role), new Claim(claim, id.ToString())], "test")),
            },
        };
    }

    public class PausedLockNotifier : DispatchProxy
    {
        public readonly TaskCompletionSource Acquired = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public readonly TaskCompletionSource Continue = new(TaskCreationOptions.RunContinuationsAsynchronously);

        protected override object Invoke(MethodInfo? method, object?[]? args)
        {
            if (method?.Name == nameof(IRealtimeNotifier.NotifyManagerEditLockChangedAsync) &&
                args?[0] is ManagerEditLockState { IsLocked: true })
            {
                Acquired.TrySetResult();
                return Continue.Task;
            }
            return Task.CompletedTask;
        }
    }
}
