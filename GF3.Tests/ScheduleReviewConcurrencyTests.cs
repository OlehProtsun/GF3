using System.Security.Claims;
using System.Net;
using System.Net.Http.Json;
using Microsoft.Extensions.DependencyInjection;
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
using WebApi.Contracts.ShiftSwaps;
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

    [Fact]
    public void ReviewTransitionsSnapshotAndAcknowledgementShareTheSequence()
    {
        var locks = new ManagerEditLockService();
        var target = ManagerEditLockTargets.Schedule(1, 10);
        Assert.Null(locks.TryAcquireReview("review", 1, "Reviewer", [target], out var changes));
        var original = Assert.Single(changes);
        var reviewSnapshot = locks.GetScheduleLockSnapshot();
        var unlocked = Assert.Single(locks.ReleaseConnection("review"));
        var empty = locks.GetScheduleLockSnapshot();
        var replacement = locks.SetLocks("replacement", 2, "Replacement", [target]);
        var acquired = Assert.Single(replacement.ChangedStates);
        var active = locks.GetScheduleLockSnapshot();

        Assert.Equal(original.Sequence, reviewSnapshot.Sequence);
        Assert.Equal(original.Sequence, Assert.Single(reviewSnapshot.States).Sequence);
        Assert.True(original.Sequence < unlocked.Sequence);
        Assert.Equal(unlocked.Sequence, empty.Sequence);
        Assert.Empty(empty.States);
        Assert.True(unlocked.Sequence < acquired.Sequence);
        Assert.Equal(acquired.Sequence, Assert.Single(replacement.RequestedStates).Sequence);
        Assert.Equal(acquired.Sequence, active.Sequence);
        Assert.Equal(acquired.Sequence, Assert.Single(active.States).Sequence);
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
        var recipient = TestDataFactory.CreateDalEmployee("Ava", "Jones", email: "ava-swap@example.com");
        createDb.Add(recipient);
        await createDb.SaveChangesAsync();
        createDb.Add(new ScheduleEmployeeModel { ScheduleId = fixture.ScheduleId, EmployeeId = recipient.Id });
        var returnSlot = TestDataFactory.CreateDalSlot(fixture.ScheduleId, 13, 1, recipient.Id, "15:00", "19:00");
        createDb.Add(returnSlot);
        await createDb.SaveChangesAsync();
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
            var swap = new ShiftSwapExecutionService(employeeDb, locks, new NoopWorkflowLogService(), notifier,
                new ScheduleVersionCommitService(employeeDb));
            var conflict = await Assert.ThrowsAsync<ContractShiftConflictException>(() => swap.Create(
                fixture.EmployeeId, employee.HttpContext, new CreateEmployeeShiftSwapRequest
                {
                    RequestKind = "exchange", ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.AfternoonSlotId,
                    TargetEmployeeId = recipient.Id, ReturnScheduleId = fixture.ScheduleId, ReturnScheduleSlotId = returnSlot.Id,
                    ReturnFromTime = "15:00", ReturnToTime = "19:00",
                }, default));
            Assert.Equal("edit_lock_conflict", conflict.Code);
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
        Assert.Empty(await persisted.ShiftSwapRequests.ToListAsync());
        var workflow = Assert.Single(await persisted.WorkflowLogEntries.ToListAsync());
        Assert.StartsWith(cancelFirst ? "Cancelled shift correction" : "Approved ", workflow.Action);
        Assert.Empty(locks.GetActiveLocks());
    }

    [Fact]
    public async Task AbortedReviewReleasesHolderWhileAcquisitionNotificationIsStalled()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await ShiftCorrectionControllerTests.SeedAsync(db);
        var employee = ShiftCorrectionControllerTests.EmployeeController(db, fixture);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(new()
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, default)).Result).Value);
        var locks = new ManagerEditLockService();
        var notifier = DispatchProxy.Create<IRealtimeNotifier, PausedLockNotifier>();
        var pause = (PausedLockNotifier)(object)notifier;
        await using var managerDb = database.CreateContext();
        var manager = new ManagerShiftCorrectionsController(managerDb, new NoopWorkflowLogService(), notifier, locks);
        SignIn(manager, AuthRoles.Manager, "manager_id", fixture.ManagerId);
        using var request = new CancellationTokenSource();
        manager.HttpContext.RequestAborted = request.Token;
        var target = ManagerEditLockTargets.Schedule(fixture.ContainerId, fixture.ScheduleId);
        var review = manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default);
        try
        {
            await pause.Acquired.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.True(locks.GetLockState(target)?.IsLocked);
            request.Cancel();
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => review.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.False(pause.Continue.Task.IsCompleted);
            Assert.False(locks.GetLockState(target)?.IsLocked);
            db.ChangeTracker.Clear();
            Assert.Equal(ShiftCorrectionStatus.Pending, (await db.ShiftCorrectionRequests.SingleAsync()).Status);
            Assert.Empty(await db.ScheduleVersions.ToListAsync());
        }
        finally
        {
            pause.Continue.TrySetResult();
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task AssignedCorrectionRevalidatesEmployeeAndPublishedSchedule(bool unpublish)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await ShiftCorrectionControllerTests.SeedAsync(db);
        var employee = ShiftCorrectionControllerTests.EmployeeController(db, fixture);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(new()
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, default)).Result).Value);
        if (unpublish)
            (await db.Schedules.FindAsync(fixture.ScheduleId))!.PublicationStatus = SchedulePublicationStatus.Private;
        else
            (await db.Employees.FindAsync(fixture.EmployeeId))!.IsDeleted = true;
        await db.SaveChangesAsync();

        await using var review = database.CreateContext();
        var manager = ShiftCorrectionControllerTests.ManagerController(review, fixture);
        await Assert.ThrowsAsync<ValidationException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default));
        db.ChangeTracker.Clear();
        Assert.Equal(ShiftCorrectionStatus.Pending, (await db.ShiftCorrectionRequests.SingleAsync()).Status);
        Assert.Equal("12:00", (await db.ScheduleSlots.FindAsync(fixture.MorningSlotId))!.ToTime);
        Assert.Empty(await db.ScheduleVersions.ToListAsync());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ConcurrentHttpRequestsRespectReviewOwnershipAndCommitExactlyOneOutcome(bool cancel)
    {
        var notifier = DispatchProxy.Create<IRealtimeNotifier, PausedLockNotifier>();
        var pause = (PausedLockNotifier)(object)notifier;
        await using var host = await ManagerWorkspaceTestHost.CreateAsync(configureServices: services => services.AddSingleton(notifier));
        await using var setup = host.Database.CreateContext();
        var graph = await setup.Schedules.SingleAsync();
        graph.PublicationStatus = SchedulePublicationStatus.Public;
        await setup.SaveChangesAsync();
        await host.Login("employee");
        using var employee = NewClient();
        var corrections = "/api/employee-shift-corrections";
        var command = new { scheduleId = graph.Id, dayOfMonth = 12, requestedFromTime = "08:00", requestedToTime = "12:00" };
        using var creation = await employee.PostAsJsonAsync(corrections, command);
        Assert.Equal(HttpStatusCode.Created, creation.StatusCode);
        var request = (await creation.Content.ReadFromJsonAsync<ShiftCorrectionRequestDto>())!;
        var schedule = $"/api/containers/{graph.ContainerId}/graphs/{graph.Id}";
        var approve = $"{schedule}/shift-corrections/{request.Id}/approve";
        await host.Login("system");
        await host.Exchange("pc");
        using var otherManager = NewClient();
        await host.Login("manager");
        await host.Exchange("pc");
        var review = host.Client.PostAsJsonAsync(approve, new { });
        try
        {
            await pause.Acquired.Task.WaitAsync(TimeSpan.FromSeconds(15));
            var competing = await Task.WhenAll(otherManager.PostAsJsonAsync(approve, new { }),
                employee.PostAsJsonAsync(corrections, command),
                otherManager.PutAsJsonAsync($"{schedule}/shift-swaps/highlight-setting", new { highlightColor = "#112233" }),
                otherManager.PutAsJsonAsync($"{schedule}/slots", new { slots = Array.Empty<object>() }));
            foreach (var response in competing)
            {
                using (response)
                {
                    Assert.Equal(HttpStatusCode.Conflict, response.StatusCode);
                    var problem = await response.Content.ReadFromJsonAsync<ProblemDetails>();
                    Assert.Equal("edit_lock_conflict", problem?.Type);
                }
            }
            Assert.Equal(HttpStatusCode.OK, (await otherManager.GetAsync(schedule)).StatusCode);
            if (cancel)
                Assert.Equal(HttpStatusCode.OK, (await employee.PostAsync($"{corrections}/{request.Id}/cancel", null)).StatusCode);
            Assert.False(review.IsCompleted);
        }
        finally
        {
            pause.Continue.TrySetResult();
        }
        Assert.Equal(cancel ? HttpStatusCode.Conflict : HttpStatusCode.OK, (await review).StatusCode);
        var retry = await host.Client.PostAsJsonAsync(approve, new { });
        Assert.Equal(cancel ? HttpStatusCode.Conflict : HttpStatusCode.BadRequest, retry.StatusCode);
        Assert.Empty(host.App.Services.GetRequiredService<IManagerEditLockService>().GetActiveLocks());
        await using var persisted = host.Database.CreateContext();
        Assert.Equal(cancel ? ShiftCorrectionStatus.Cancelled : ShiftCorrectionStatus.Approved,
            (await persisted.ShiftCorrectionRequests.SingleAsync()).Status);
        Assert.Equal(cancel ? 0 : 1, await persisted.ScheduleVersions.CountAsync());
        Assert.Equal(cancel ? 0 : 1, await persisted.ScheduleSlots.CountAsync());
        Assert.Equal(cancel ? 0 : 1, await persisted.ScheduleEmployees.CountAsync());

        HttpClient NewClient()
        {
            var client = new HttpClient { BaseAddress = host.Client.BaseAddress };
            client.DefaultRequestHeaders.Authorization = host.Client.DefaultRequestHeaders.Authorization;
            return client;
        }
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
