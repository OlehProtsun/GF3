using System.Data.Common;
using SlotStatus = BusinessLogicLayer.Contracts.Enums.SlotStatus;
using BusinessLogicLayer.Generators;
using BusinessLogicLayer.Services;
using DataAccessLayer.Repositories;
using Microsoft.EntityFrameworkCore.Diagnostics;
using BusinessLogicLayer.Common;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.ShiftCorrections;
using WebApi.Controllers;
using WebApi.Realtime;
using WebApi.Services;
using WebApi.ShiftSwaps;
using static GF3.Tests.Infrastructure.ShiftSwapScenarioFactory;

namespace GF3.Tests;

public sealed class EmployeeSwapOverdueLifecycleTests
{
    [Theory]
    [InlineData(2028, 2, 29, "2028-02-29T23:00:00Z", "2028-03-07T23:00:00Z", false)]
    [InlineData(2027, 3, 26, "2027-03-26T23:00:00Z", "2027-04-02T22:00:00Z", false)]
    [InlineData(2027, 10, 29, "2027-10-29T22:00:00Z", "2027-11-05T23:00:00Z", true)]
    [InlineData(2026, 12, 31, "2026-12-31T23:00:00Z", "2027-01-07T23:00:00Z", true)]
    public async Task NormalLifecycleUsesWarsawMidnightAcrossCalendarChanges(
        int year, int month, int day, string overdueUtc, string deadlineUtc, bool isPrivate)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        var overdue = DateTimeOffset.Parse(overdueUtc);
        var deadline = DateTimeOffset.Parse(deadlineUtc);
        var clock = new TestClock(overdue.AddSeconds(-1));
        await using var db = database.CreateContext();
        var scenario = new ShiftSwapScenario(Scope: isPrivate ? SwapScope.Private : SwapScope.Public);
        var fixture = await SeedAsync(db, scenario);
        var schedule = await db.Schedules.FindAsync(fixture.SourceSchedule);
        schedule!.Year = year;
        schedule.Month = month;
        (await db.ScheduleSlots.FindAsync(fixture.SourceSlot))!.DayOfMonth = day;
        await db.SaveChangesAsync();
        var lifecycle = Lifecycle(db, clock);
        await lifecycle.InitializeAsync(default);
        var offer = await Engine(db, clock).Create(fixture.Owner, ContractTestFactory.Employee(fixture.Owner),
            Request(fixture, scenario), default);

        await lifecycle.ScanAsync(default);
        Assert.Null((await ReadOffer(db, offer.Id)).OverdueNotifiedAtUtc);

        clock.Now = overdue;
        await lifecycle.ScanAsync(default);
        if (isPrivate)
        {
            clock.Now = deadline;
            await lifecycle.ScanAsync(default);
            var pending = await ReadOffer(db, offer.Id);
            Assert.Equal(ShiftSwapStatus.Open, pending.Status);
            Assert.Null(pending.OverdueNotifiedAtUtc);
            Assert.Null(pending.AutoCancelAtUtc);
            return;
        }

        var warned = await ReadOffer(db, offer.Id);
        Assert.Equal(ShiftSwapStatus.Open, warned.Status);
        Assert.Equal(overdue.UtcDateTime, warned.OverdueNotifiedAtUtc);
        Assert.Null(warned.AutoCancelAtUtc);
        var visible = await Engine(db, clock).GetVisible(fixture.Owner, ContractTestFactory.Employee(fixture.Owner), default);
        Assert.Equal(deadline, Assert.Single(visible).AutoCancelAtUtc);

        clock.Now = deadline.AddSeconds(-1);
        await lifecycle.ScanAsync(default);
        var stillOpen = await ReadOffer(db, offer.Id);
        Assert.Equal(ShiftSwapStatus.Open, stillOpen.Status);
        Assert.Equal(warned.OverdueNotifiedAtUtc, stillOpen.OverdueNotifiedAtUtc);

        clock.Now = deadline;
        await lifecycle.ScanAsync(default);
        var cancelled = await ReadOffer(db, offer.Id);
        Assert.Equal(ShiftSwapStatus.Cancelled, cancelled.Status);
        Assert.Equal(deadline, cancelled.CancelledAtUtc);
        Assert.Equal("overdue_auto_cancel", cancelled.CancellationReason);
    }

    [Fact]
    public async Task FirstActivationGrantsFullGraceAndLaterStartupKeepsExistingDeadlines()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        // 14:30 Warsaw, with a DST change before the new deadline.
        var activation = new DateTimeOffset(2027, 3, 25, 13, 30, 0, TimeSpan.Zero);
        var rolloutDeadline = new DateTime(2027, 4, 1, 12, 30, 0, DateTimeKind.Utc);
        var clock = new TestClock(activation);
        int oldId, recentId, currentId, managerId, acceptedId, cancelledId, invalidId, ownerlessId, privateId;
        SwapFixture fixture;
        await using (var db = database.CreateContext())
        {
            fixture = await SeedAsync(db, new());
            var schedule = (await db.Schedules.FindAsync(fixture.SourceSchedule))!;
            schedule.Year = 2027;
            schedule.Month = 3;
            var older = OldOffer(fixture, fixture.SourceSlot, activation.AddMonths(-1));
            var recent = OldOffer(fixture, await AddSlot(db, fixture, 23), activation.AddDays(-4));
            var current = OldOffer(fixture, await AddSlot(db, fixture, 26), activation.AddDays(-1));
            var manager = OldOffer(fixture, fixture.SourceSlot, activation.AddMonths(-1));
            manager.IsManagerCreated = true;
            var accepted = OldOffer(fixture, fixture.SourceSlot, activation.AddMonths(-1));
            accepted.Status = ShiftSwapStatus.Accepted;
            accepted.AcceptedAtUtc = activation.AddDays(-10);
            var cancelled = OldOffer(fixture, fixture.SourceSlot, activation.AddMonths(-1));
            cancelled.Status = ShiftSwapStatus.Cancelled;
            cancelled.CancelledAtUtc = activation.AddDays(-10);
            var invalidFixture = fixture with { SourceSchedule = fixture.ReturnSchedule };
            var invalidSchedule = (await db.Schedules.FindAsync(invalidFixture.SourceSchedule))!;
            invalidSchedule.Year = 2027;
            invalidSchedule.Month = 2;
            var invalid = OldOffer(invalidFixture, await AddSlot(db, invalidFixture, 30), activation.AddDays(-1));
            var ownerless = OldOffer(fixture, fixture.SourceSlot, activation.AddDays(-1));
            ownerless.FromEmployeeId = null;
            var privateOffer = OldOffer(fixture, fixture.SourceSlot, activation.AddMonths(-1));
            privateOffer.Visibility = ShiftSwapVisibility.Private;
            privateOffer.TargetEmployeeId = fixture.Target;
            db.AddRange(older, recent, current, manager, accepted, cancelled, invalid, ownerless, privateOffer);
            await db.SaveChangesAsync();
            (oldId, recentId, currentId, managerId, acceptedId, cancelledId, invalidId, ownerlessId) =
                (older.Id, recent.Id, current.Id, manager.Id, accepted.Id, cancelled.Id, invalid.Id, ownerless.Id);

            privateId = privateOffer.Id;
            await Lifecycle(db, clock).InitializeAsync(default);
            await Lifecycle(db, clock).ScanAsync(default);
        }

        clock.Now = activation.AddDays(1);
        await using var restarted = database.CreateContext();
        await Lifecycle(restarted, clock).InitializeAsync(default);
        await Lifecycle(restarted, clock).ScanAsync(default);
        foreach (var id in new[] { oldId, recentId })
        {
            var offer = await ReadOffer(restarted, id);
            Assert.Equal(ShiftSwapStatus.Open, offer.Status);
            Assert.Equal(rolloutDeadline, offer.AutoCancelAtUtc);
            Assert.Equal(activation.UtcDateTime, offer.OverdueNotifiedAtUtc);
        }
        foreach (var id in new[] { currentId, managerId, acceptedId, cancelledId, invalidId, ownerlessId, privateId })
        {
            var offer = await ReadOffer(restarted, id);
            Assert.Null(offer.OverdueNotifiedAtUtc);
            Assert.Null(offer.CancellationReason);
            if (id != currentId)
                Assert.Null(offer.AutoCancelAtUtc);
        }
        Assert.Equal(ShiftSwapStatus.Accepted, (await ReadOffer(restarted, acceptedId)).Status);
        Assert.Equal(ShiftSwapStatus.Cancelled, (await ReadOffer(restarted, cancelledId)).Status);

        var newPastSlot = await AddSlot(restarted, fixture, 24);
        var request = Request(fixture, new());
        request.ScheduleSlotId = newPastSlot;
        var created = await Engine(restarted, clock).Create(fixture.Owner,
            ContractTestFactory.Employee(fixture.Owner), request, default);
        await Lifecycle(restarted, clock).ScanAsync(default);
        // March 24 + 8 days is April 1 at midnight Warsaw, distinct from rollout activation time.
        Assert.Equal(new DateTime(2027, 3, 31, 22, 0, 0, DateTimeKind.Utc),
            (await Engine(restarted, clock).GetVisible(fixture.Owner, ContractTestFactory.Employee(fixture.Owner), default))
                .Single(x => x.Id == created.Id).AutoCancelAtUtc?.UtcDateTime);

        clock.Now = new DateTimeOffset(rolloutDeadline);
        await Lifecycle(restarted, clock).ScanAsync(default);
        foreach (var id in new[] { oldId, recentId, created.Id })
            Assert.Equal(ShiftSwapStatus.Cancelled, (await ReadOffer(restarted, id)).Status);
        foreach (var id in new[] { currentId, managerId, invalidId, ownerlessId, privateId })
            Assert.Equal(ShiftSwapStatus.Open, (await ReadOffer(restarted, id)).Status);
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(true, false)]
    [InlineData(false, true)]
    public async Task ManualAndAutomaticCancellationReleaseReservationsWithTheSameDomainEffects(
        bool automatic, bool exchange)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var scenario = new ShiftSwapScenario(Kind: exchange ? SwapKind.Exchange : SwapKind.Give,
            DayRelation: DayRelation.DifferentYear);
        var fixture = exchange ? await SeedAsync(db, scenario) : await ContractTestFactory.SeedAsync(db);
        var firstDay = await SourceDay(db, fixture);
        var clock = new TestClock(WarsawTime(firstDay));
        var lifecycle = Lifecycle(db, clock);
        await lifecycle.InitializeAsync(default);
        var engine = Engine(db, clock);
        var owner = ContractTestFactory.Employee(fixture.Owner);
        var recipient = ContractTestFactory.Employee(fixture.Target);
        var offer = await engine.Create(fixture.Owner, owner, Request(fixture, scenario), default);
        if (!exchange)
        {
            await db.EmploymentContractSettings.ExecuteUpdateAsync(update => update
                .SetProperty(settings => settings.RequirePickupApproval, true));
            await ContractTestFactory.Approvals(db, engine).CreateClaimRequestAsync(fixture.Target,
                new() { ShiftSwapRequestId = offer.Id }, recipient);
        }

        var ids = new[] { fixture.SourceSlot, fixture.ReturnSlot };
        var assignments = await ReadAssignmentIntervalsAsync(db);
        Assert.Equal((exchange ? ids : [fixture.SourceSlot]).Order(),
            (await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(db, ids, default)).Order());
        await AssertCorrectionBlocked(db, fixture, returnSide: false);
        if (exchange)
            await AssertCorrectionBlocked(db, fixture, returnSide: true);

        clock.Now = WarsawTime(firstDay.AddDays(8));
        if (automatic)
            await lifecycle.ScanAsync(default);
        else
            await engine.Cancel(fixture.Owner, owner, offer.Id, default);

        Assert.Equal(assignments, await ReadAssignmentIntervalsAsync(db));
        Assert.Empty(await db.ScheduleVersions.ToListAsync());
        Assert.Empty(await db.ShiftSwapHistories.ToListAsync());
        Assert.Empty(await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(db, ids, default));
        var saved = await ReadOffer(db, offer.Id);
        Assert.Equal(ShiftSwapStatus.Cancelled, saved.Status);
        Assert.NotNull(saved.CancelledAtUtc);
        Assert.Equal(automatic ? "overdue_auto_cancel" : null, saved.CancellationReason);
        if (!exchange)
            Assert.Equal("expired", (await db.ContractShiftApprovalRequests.AsNoTracking().SingleAsync()).Status);
        var history = Assert.Single(await engine.GetVisible(fixture.Owner, owner, default), item => item.Id == offer.Id);
        Assert.Equal("cancelled", history.Status);
        Assert.False(history.CanAccept);
        Assert.False(history.CanCancel);
        Assert.Equal(firstDay.Day, history.DayOfMonth);
        Assert.Equal("09:00", history.FromTime);
        Assert.Equal("17:00", history.ToTime);
        if (exchange)
        {
            var otherHistory = Assert.Single(await engine.GetVisible(fixture.Target, recipient, default), item => item.Id == offer.Id);
            Assert.Equal("cancelled", otherHistory.Status);
            Assert.Equal(fixture.ReturnSlot, otherHistory.ReturnScheduleSlotId);
            Assert.Equal("09:00", otherHistory.ReturnFromTime);
            Assert.Equal("17:00", otherHistory.ReturnToTime);
        }

        var expired = await Assert.ThrowsAsync<ContractShiftConflictException>(() => engine.Create(fixture.Owner, owner,
            Request(fixture, new()), default));
        Assert.Equal("SWAP_OFFER_DEADLINE_PASSED", expired.Code);
        await AssertCorrectionCanBeCreated(db, fixture, returnSide: false);
        if (exchange)
        {
            var availableReturn = new ShiftSwapScenario(Scope: SwapScope.Private);
            var returnFixture = fixture with { SourceSchedule = fixture.ReturnSchedule, SourceSlot = fixture.ReturnSlot,
                Owner = fixture.Target, Target = fixture.Owner };
            foreach (var scope in new[] { availableReturn.Scope, SwapScope.Public })
            {
                var replacement = await engine.Create(fixture.Target, recipient,
                    Request(returnFixture, availableReturn with { Scope = scope }), default);
                await engine.Cancel(fixture.Target, recipient, replacement.Id, default);
            }
            await AssertCorrectionCanBeCreated(db, fixture, returnSide: true);
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task PrivateOfferCanBePreviewedCreatedAndAcceptedAfterPublicDeadline(bool exchange)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var scenario = new ShiftSwapScenario(Kind: exchange ? SwapKind.Exchange : SwapKind.Give, Scope: SwapScope.Private);
        var fixture = await SeedAsync(db, scenario);
        var day = await SourceDay(db, fixture);
        var clock = new TestClock(WarsawTime(day.AddDays(9)));
        var engine = Engine(db, clock);
        var lifecycle = Lifecycle(db, clock);
        await lifecycle.InitializeAsync(default);
        var owner = ContractTestFactory.Employee(fixture.Owner);
        var target = ContractTestFactory.Employee(fixture.Target);
        var request = Request(fixture, scenario);

        var publicError = await Assert.ThrowsAsync<ContractShiftConflictException>(() =>
            engine.Preview(fixture.Owner, owner, Request(fixture, new()), default));
        Assert.Equal("SWAP_OFFER_DEADLINE_PASSED", publicError.Code);
        if (exchange)
        {
            var candidates = await engine.GetReturnCandidates(fixture.Owner, owner, request.ScheduleId, request.ScheduleSlotId,
                request.FromTime!, request.ToTime!, fixture.Target, default);
            Assert.Contains(candidates.Items, item => item.SlotId == fixture.ReturnSlot && item.CanSelect);
        }
        Assert.True((await engine.Preview(fixture.Owner, owner, request, default)).IsValid);
        var created = await engine.Create(fixture.Owner, owner, request, default);
        Assert.Equal("private", created.Visibility);
        // Ignore markers written by the old lifecycle even when a pending private offer already has them.
        var previousDeadline = clock.Now.AddHours(-1).UtcDateTime;
        var previousWarning = clock.Now.AddDays(-1).UtcDateTime;
        await db.ShiftSwapRequests.Where(item => item.Id == created.Id).ExecuteUpdateAsync(setters => setters
            .SetProperty(item => item.AutoCancelAtUtc, previousDeadline)
            .SetProperty(item => item.OverdueNotifiedAtUtc, previousWarning));
        db.ChangeTracker.Clear();
        await lifecycle.ScanAsync(default);
        await engine.ProcessOverdueAsync(created.Id, default);

        var own = Assert.Single(await engine.GetVisible(fixture.Owner, owner, default));
        Assert.Null(own.AutoCancelAtUtc);
        Assert.Null(own.OverdueNotifiedAtUtc);
        Assert.Null(own.OverdueAtUtc);
        var incoming = Assert.Single(await engine.GetVisible(fixture.Target, target, default));
        Assert.True(incoming.CanAccept);
        Assert.Equal("accepted", (await engine.Accept(fixture.Target, target, created.Id, default)).Status);
    }

    [Fact]
    public async Task PartialClaimRemainsAcceptedWhileItsResidualOffersExpire()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db, new());
        var firstDay = await SourceDay(db, fixture);
        var clock = new TestClock(WarsawTime(firstDay));
        var lifecycle = Lifecycle(db, clock);
        await lifecycle.InitializeAsync(default);
        var engine = Engine(db, clock);
        var request = Request(fixture, new());
        request.AllowPartialAcceptance = true;
        var offer = await engine.Create(fixture.Owner, ContractTestFactory.Employee(fixture.Owner), request, default);
        await engine.Accept(fixture.Target, ContractTestFactory.Employee(fixture.Target), offer.Id, default,
            new() { FromTime = "11:00", ToTime = "15:00" });
        var assignments = await ReadAssignmentIntervalsAsync(db);
        var residuals = await db.ShiftSwapRequests.AsNoTracking().Where(item => item.Status == ShiftSwapStatus.Open)
            .OrderBy(item => item.OfferedFromTime).ToListAsync();
        Assert.Equal(new (string?, string?)[] { ("09:00", "11:00"), ("15:00", "17:00") },
            residuals.Select(item => (item.OfferedFromTime, item.OfferedToTime)));

        clock.Now = WarsawTime(firstDay.AddDays(18));
        await lifecycle.ScanAsync(default);
        Assert.Equal(ShiftSwapStatus.Accepted, (await ReadOffer(db, offer.Id)).Status);
        Assert.Equal(offer.Id, (await db.ShiftSwapHistories.SingleAsync()).SourceShiftSwapRequestId);
        foreach (var residual in residuals)
        {
            var saved = await ReadOffer(db, residual.Id);
            Assert.Equal(ShiftSwapStatus.Cancelled, saved.Status);
            Assert.Equal(WarsawTime(firstDay.AddDays(1)).UtcDateTime, saved.OverdueNotifiedAtUtc);
        }
        Assert.Equal(assignments, await ReadAssignmentIntervalsAsync(db));
    }

    [Fact]
    public async Task InterruptedInitializationRollsBackGraceAndCanBeRetriedOnStartup()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        int offerId;
        TestClock clock;
        await using (var db = database.CreateContext())
        {
            var fixture = await SeedAsync(db, new());
            var day = await SourceDay(db, fixture);
            clock = new TestClock(WarsawTime(day.AddDays(20)));
            var offer = OldOffer(fixture, fixture.SourceSlot, WarsawTime(day));
            db.Add(offer);
            await db.SaveChangesAsync();
            offerId = offer.Id;
            await db.Database.ExecuteSqlRawAsync("""
                CREATE TRIGGER fail_lifecycle_activation BEFORE UPDATE OF swap_lifecycle_activated_at_utc ON employment_contract_settings
                BEGIN SELECT RAISE(ABORT, 'injected startup failure'); END
                """);

            var failure = await Assert.ThrowsAsync<SqliteException>(() => Lifecycle(db, clock).InitializeAsync(default));
            Assert.Contains("injected startup failure", failure.Message);
        }
        await using var restarted = database.CreateContext();
        Assert.Null((await restarted.EmploymentContractSettings.AsNoTracking().SingleAsync()).SwapLifecycleActivatedAtUtc);
        var rolledBack = await ReadOffer(restarted, offerId);
        Assert.Equal(ShiftSwapStatus.Open, rolledBack.Status);
        Assert.Null(rolledBack.OverdueNotifiedAtUtc);
        Assert.Null(rolledBack.AutoCancelAtUtc);
        await restarted.Database.ExecuteSqlRawAsync("DROP TRIGGER fail_lifecycle_activation");

        clock.Now = clock.Now.AddHours(3);
        var retryTime = clock.Now;
        await Lifecycle(restarted, clock).InitializeAsync(default);
        var retried = await ReadOffer(restarted, offerId);
        Assert.Equal(ShiftSwapStatus.Open, retried.Status);
        Assert.Equal(retryTime.UtcDateTime, retried.OverdueNotifiedAtUtc);
        Assert.NotNull(retried.AutoCancelAtUtc);
        Assert.NotNull((await restarted.EmploymentContractSettings.AsNoTracking().SingleAsync()).SwapLifecycleActivatedAtUtc);
    }

    [Fact]
    public async Task InterruptedCancellationKeepsApprovalReservedUntilRetryCommits()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        int offerId;
        TestClock clock;
        SwapFixture fixture;
        await using (var db = database.CreateContext())
        {
            fixture = await ContractTestFactory.SeedAsync(db);
            var day = await SourceDay(db, fixture);
            clock = new TestClock(WarsawTime(day));
            var engine = Engine(db, clock);
            var lifecycle = Lifecycle(db, clock);
            await lifecycle.InitializeAsync(default);
            var offer = await engine.Create(fixture.Owner, ContractTestFactory.Employee(fixture.Owner),
                Request(fixture, new()), default);
            offerId = offer.Id;
            await ContractTestFactory.Approvals(db, engine).CreateClaimRequestAsync(fixture.Target,
                new() { ShiftSwapRequestId = offer.Id }, ContractTestFactory.Employee(fixture.Target));
            await db.Database.ExecuteSqlRawAsync("""
                CREATE TRIGGER fail_lifecycle_approval BEFORE UPDATE OF status ON contract_shift_approval_request
                WHEN NEW.status = 'expired'
                BEGIN SELECT RAISE(ABORT, 'injected cancellation failure'); END
                """);

            clock.Now = WarsawTime(day.AddDays(8));
            await lifecycle.ScanAsync(default);
        }

        await using var restarted = database.CreateContext();
        Assert.Equal(ShiftSwapStatus.Open, (await ReadOffer(restarted, offerId)).Status);
        Assert.Equal("pending", (await restarted.ContractShiftApprovalRequests.AsNoTracking().SingleAsync()).Status);
        Assert.Contains(fixture.SourceSlot, await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(
            restarted, [fixture.SourceSlot], default));
        await restarted.Database.ExecuteSqlRawAsync("DROP TRIGGER fail_lifecycle_approval");
        await Lifecycle(restarted, clock).InitializeAsync(default);
        await Lifecycle(restarted, clock).ScanAsync(default);
        Assert.Equal(ShiftSwapStatus.Cancelled, (await ReadOffer(restarted, offerId)).Status);
        Assert.Equal("expired", (await restarted.ContractShiftApprovalRequests.AsNoTracking().SingleAsync()).Status);
        Assert.Empty(await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(restarted, [fixture.SourceSlot], default));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task DeadlineBlocksAcceptanceEvenBeforeTheWorkerScans(bool managerApproval)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = managerApproval ? await ContractTestFactory.SeedAsync(db) : await SeedAsync(db, new());
        var day = await SourceDay(db, fixture);
        var clock = new TestClock(WarsawTime(day));
        var engine = Engine(db, clock);
        await Lifecycle(db, clock).InitializeAsync(default);
        var recipient = ContractTestFactory.Employee(fixture.Target);
        var offer = await engine.Create(fixture.Owner, ContractTestFactory.Employee(fixture.Owner),
            Request(fixture, new()), default);
        var approvals = ContractTestFactory.Approvals(db, engine);
        var approvalId = managerApproval
            ? (await approvals.CreateClaimRequestAsync(fixture.Target,
                new() { ShiftSwapRequestId = offer.Id }, recipient)).Id
            : (int?)null;
        var assignments = await ReadAssignmentIntervalsAsync(db);
        clock.Now = WarsawTime(day.AddDays(8));

        var error = await Assert.ThrowsAsync<ContractShiftConflictException>(() => managerApproval
            ? approvals.ApproveAsync(99, fixture.Container, fixture.SourceSchedule, approvalId!.Value, ContractTestFactory.Manager())
            : (Task)engine.Accept(fixture.Target, recipient, offer.Id, default));
        if (managerApproval)
        {
            Assert.Equal("CONTRACT_APPROVAL_EXPIRED", error.Code);
            Assert.Equal("expired", (await db.ContractShiftApprovalRequests.AsNoTracking().SingleAsync()).Status);
        }
        else
            Assert.Equal("SWAP_OFFER_DEADLINE_PASSED", error.Code);
        Assert.Equal(ShiftSwapStatus.Open, (await ReadOffer(db, offer.Id)).Status);
        Assert.Equal(assignments, await ReadAssignmentIntervalsAsync(db));
        Assert.Empty(await db.ShiftSwapHistories.ToListAsync());
    }

    [Theory]
    [InlineData("accept")]
    [InlineData("approve")]
    [InlineData("cancel")]
    public async Task ConcurrentScansAndEmployeeOrManagerWriteLeaveOneTerminalState(string competingWrite)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var seed = database.CreateContext();
        var fixture = competingWrite == "approve" ? await ContractTestFactory.SeedAsync(seed) : await SeedAsync(seed, new());
        var day = await SourceDay(seed, fixture);
        var clock = new TestClock(WarsawTime(day));
        await Lifecycle(seed, clock).InitializeAsync(default);
        var owner = ContractTestFactory.Employee(fixture.Owner);
        var recipient = ContractTestFactory.Employee(fixture.Target);
        var engine = Engine(seed, clock);
        var offer = await engine.Create(fixture.Owner, owner, Request(fixture, new()), default);
        var approvalId = competingWrite == "approve"
            ? (await ContractTestFactory.Approvals(seed, engine).CreateClaimRequestAsync(fixture.Target,
                new() { ShiftSwapRequestId = offer.Id }, recipient)).Id
            : (int?)null;
        var assignments = await ReadAssignmentIntervalsAsync(seed);
        clock.Now = WarsawTime(day.AddDays(8));

        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        Task Scan() => Task.Run(async () =>
        {
            await gate.Task;
            await using var context = database.CreateContext();
            await Lifecycle(context, clock).ScanAsync(default);
        });

        var scans = new[] { Scan(), Scan() };
        var contender = Task.Run(async () =>
        {
            await gate.Task;
            await using var context = database.CreateContext();
            var execution = Engine(context, clock);
            return await Record.ExceptionAsync(() => competingWrite switch
            {
                "accept" => execution.Accept(fixture.Target, recipient, offer.Id, default),
                "approve" => ContractTestFactory.Approvals(context, execution).ApproveAsync(
                    99, fixture.Container, fixture.SourceSchedule, approvalId!.Value, ContractTestFactory.Manager()),
                "cancel" => execution.Cancel(fixture.Owner, owner, offer.Id, default),
                _ => throw new InvalidOperationException(competingWrite),
            });
        });
        gate.SetResult();
        await Task.WhenAll(scans);
        var error = await contender;

        await using var persisted = database.CreateContext();
        var terminal = await ReadOffer(persisted, offer.Id);
        Assert.Equal(ShiftSwapStatus.Cancelled, terminal.Status);
        if (competingWrite == "cancel" && error is null)
            Assert.Null(terminal.CancellationReason);
        else
        {
            Assert.True(error is ValidationException or ContractShiftConflictException, error?.ToString());
            Assert.Equal("overdue_auto_cancel", terminal.CancellationReason);
        }
        if (approvalId is not null)
            Assert.Equal("expired", (await persisted.ContractShiftApprovalRequests.SingleAsync()).Status);
        Assert.Equal(assignments, await ReadAssignmentIntervalsAsync(persisted));
        Assert.Empty(await persisted.ShiftSwapHistories.ToListAsync());
        Assert.Empty(await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(persisted, [fixture.SourceSlot], default));
    }

    [Fact]
    public async Task ExpiringOneIntervalPreservesAnIndependentReservationOnTheSameSlot()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db, new());
        var day = await SourceDay(db, fixture);
        var clock = new TestClock(WarsawTime(day));
        var engine = Engine(db, clock);
        var owner = ContractTestFactory.Employee(fixture.Owner);

        var suffix = await engine.Create(fixture.Owner, owner, Request(fixture, new(SourcePart: SwapPart.Suffix)), default);
        clock.Now = WarsawTime(day.AddDays(3));
        var lifecycle = Lifecycle(db, clock);
        await lifecycle.InitializeAsync(default);
        var prefix = await engine.Create(fixture.Owner, owner, Request(fixture, new(SourcePart: SwapPart.Prefix)), default);

        clock.Now = WarsawTime(day.AddDays(8));
        await lifecycle.ScanAsync(default);

        Assert.Equal(ShiftSwapStatus.Cancelled, (await ReadOffer(db, prefix.Id)).Status);
        Assert.Equal(ShiftSwapStatus.Open, (await ReadOffer(db, suffix.Id)).Status);
        var slot = (await db.ScheduleSlots.FindAsync(fixture.SourceSlot))!;
        var offers = await db.ShiftSwapRequests.AsNoTracking().ToListAsync();
        var reservations = ShiftSwapReservationRules.ForSlot(offers, slot);
        Assert.Equal(suffix.Id, Assert.Single(reservations).RequestId);
        Assert.Equal(new ShiftSwapRules.ShiftSwapPeriod("09:00", "13:00"),
            Assert.Single(ShiftSwapReservationRules.GetFreeWindows(slot, reservations)));
    }
    [Fact]
    public async Task ReturnScheduleCheckoutAfterPrivateOwnerCancellationPreservesAssignmentsAndHistory()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var scenario = new ShiftSwapScenario(Kind: SwapKind.Exchange);
        var fixture = await SeedAsync(db, scenario);
        var day = await SourceDay(db, fixture);
        var clock = new TestClock(WarsawTime(day));
        var lifecycle = Lifecycle(db, clock);
        await lifecycle.InitializeAsync(default);
        var engine = Engine(db, clock);
        var owner = ContractTestFactory.Employee(fixture.Owner);
        var target = ContractTestFactory.Employee(fixture.Target);
        var writer = new ScheduleVersionCommitService(db);
        var baseline = (await writer.CommitAsync(fixture.ReturnSchedule, null, "before exchange", default))!;
        var assignments = await ReadAssignmentIntervalsAsync(db);
        var offer = await engine.Create(fixture.Owner, owner, Request(fixture, scenario), default);
        var versions = new GraphVersionsController(db, new NoopWorkflowLogService(), new NoopRealtimeNotifier(), writer)
        {
            ControllerContext = new ControllerContext { HttpContext = ContractTestFactory.Manager() },
        };

        clock.Now = WarsawTime(day.AddDays(1));
        await lifecycle.ScanAsync(default);
        Assert.IsType<ConflictObjectResult>((await versions.Checkout(fixture.Container, fixture.ReturnSchedule, baseline.Id, default)).Result);
        var ownerOpen = Assert.Single(await engine.GetVisible(fixture.Owner, owner, default), item => item.Id == offer.Id);
        var targetOpen = Assert.Single(await engine.GetVisible(fixture.Target, target, default), item => item.Id == offer.Id);
        Assert.Null(ownerOpen.OverdueNotifiedAtUtc);
        Assert.Null(targetOpen.OverdueNotifiedAtUtc);
        Assert.Null(ownerOpen.AutoCancelAtUtc);
        Assert.Null(targetOpen.AutoCancelAtUtc);

        clock.Now = WarsawTime(day.AddDays(8));
        await lifecycle.ScanAsync(default);
        Assert.IsType<ConflictObjectResult>((await versions.Checkout(fixture.Container, fixture.ReturnSchedule, baseline.Id, default)).Result);
        await engine.Cancel(fixture.Owner, owner, offer.Id, default);
        Assert.IsType<OkObjectResult>((await versions.Checkout(fixture.Container, fixture.ReturnSchedule, baseline.Id, default)).Result);
        db.ChangeTracker.Clear();
        Assert.Equal(assignments.Select(slot => slot with { SlotId = 0 }),
            (await ReadAssignmentIntervalsAsync(db)).Select(slot => slot with { SlotId = 0 }));

        var ownerHistory = Assert.Single(await engine.GetVisible(fixture.Owner, owner, default), item => item.Id == offer.Id);
        var targetHistory = Assert.Single(await engine.GetVisible(fixture.Target, target, default), item => item.Id == offer.Id);
        Assert.Equal("cancelled", ownerHistory.Status);
        Assert.Equal("cancelled", targetHistory.Status);
        Assert.Equal(ownerOpen.OverdueNotifiedAtUtc, ownerHistory.OverdueNotifiedAtUtc);
        Assert.Null(targetHistory.OverdueNotifiedAtUtc);
        Assert.Equal(offer.ReturnScheduleName, ownerHistory.ReturnScheduleName);
        Assert.Equal(offer.ReturnFromTime, ownerHistory.ReturnFromTime);
        Assert.Equal(offer.ReturnToTime, ownerHistory.ReturnToTime);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task ScanSerializesWithScheduleEditOrPublication(bool publish)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var editor = database.CreateContext();
        var fixture = await SeedAsync(editor, new());
        var originalDay = await SourceDay(editor, fixture);
        var movedDay = originalDay.AddDays(10);
        var clock = new TestClock(WarsawTime(originalDay));
        await Lifecycle(editor, clock).InitializeAsync(default);
        var owner = ContractTestFactory.Employee(fixture.Owner);
        var offer = await Engine(editor, clock).Create(fixture.Owner, owner, Request(fixture, new()), default);
        clock.Now = WarsawTime(originalDay.AddDays(1));
        await Lifecycle(editor, clock).ScanAsync(default);
        editor.ChangeTracker.Clear();
        var manager = new ContainersController(new ContainerService(
            new ContainerRepository(editor), new ScheduleRepository(editor), new SchedulePresetRepository(editor),
            new ScheduleSlotRepository(editor), new ScheduleEmployeeRepository(editor),
            new ScheduleCellStyleRepository(editor), new AvailabilityGroupRepository(editor),
            new ScheduleGenerator(), db: editor), new NoopWorkflowLogService(), new NoopRealtimeNotifier())
        {
            ControllerContext = new ControllerContext { HttpContext = ContractTestFactory.Manager() },
        };

        if (publish)
            Assert.IsType<NoContentResult>(await manager.UpdateGraphsPublication(fixture.Container,
                new() { PublicationStatus = "private" }, default));
        var originalAssignments = await ReadAssignmentIntervalsAsync(editor);

        // Hold the manager's write open while the worker selects a candidate.
        clock.Now = WarsawTime(originalDay.AddDays(8));
        var scanGate = new PauseBeforeFirstWriteTransaction();
        var options = new DbContextOptionsBuilder<AppDbContext>().UseSqlite(database.ConnectionString)
            .AddInterceptors(scanGate).Options;
        await using var worker = new AppDbContext(options);
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        Task inFlight;
        await using (var transaction = await editor.Database.BeginTransactionAsync(timeout.Token))
        {
            if (publish)
                Assert.IsType<NoContentResult>(await manager.UpdateGraphsPublication(fixture.Container,
                    new() { PublicationStatus = "public", AllowSwap = true }, timeout.Token));
            else
                Assert.IsType<NoContentResult>(await manager.UpdateGraphSlot(fixture.Container,
                    fixture.SourceSchedule, fixture.SourceSlot, new()
                    {
                        DayOfMonth = movedDay.Day, SlotNo = 1, EmployeeId = fixture.Owner,
                        FromTime = "09:00", ToTime = "17:00", Status = SlotStatus.ASSIGNED,
                    }, timeout.Token));
            inFlight = Task.Run(() => Lifecycle(worker, clock).ScanAsync(timeout.Token));
            try
            {
                await scanGate.Started.Task.WaitAsync(timeout.Token);
                await transaction.CommitAsync(timeout.Token);
            }
            finally
            {
                scanGate.Continue.TrySetResult();
            }
        }
        await inFlight;

        await using var read = database.CreateContext();
        var result = await ReadOffer(read, offer.Id);
        Assert.Equal(WarsawTime(originalDay.AddDays(1)).UtcDateTime, result.OverdueNotifiedAtUtc);
        if (publish)
        {
            Assert.Equal(ShiftSwapStatus.Cancelled, result.Status);
            var schedule = await read.Schedules.AsNoTracking().SingleAsync(x => x.Id == fixture.SourceSchedule);
            Assert.Equal(SchedulePublicationStatus.Public, schedule.PublicationStatus);
            Assert.Equal(originalAssignments, await ReadAssignmentIntervalsAsync(read));
            var history = await Engine(read, clock).GetVisible(fixture.Owner, owner, default);
            Assert.Equal("cancelled", Assert.Single(history, x => x.Id == offer.Id).Status);
            return;
        }

        Assert.Equal(ShiftSwapStatus.Open, result.Status);
        var assignments = await ReadAssignmentIntervalsAsync(read);
        Assert.Equal(movedDay.Day, Assert.Single(assignments, slot => slot.SlotId == fixture.SourceSlot).Day);

        clock.Now = WarsawTime(movedDay.AddDays(1));
        await Lifecycle(worker, clock).ScanAsync(timeout.Token);
        Assert.Equal(ShiftSwapStatus.Open, (await ReadOffer(read, offer.Id)).Status);

        clock.Now = WarsawTime(movedDay.AddDays(8));
        await Lifecycle(worker, clock).ScanAsync(timeout.Token);
        Assert.Equal(ShiftSwapStatus.Cancelled, (await ReadOffer(read, offer.Id)).Status);
        Assert.Equal(assignments, await ReadAssignmentIntervalsAsync(read));
    }

    private sealed class PauseBeforeFirstWriteTransaction : DbTransactionInterceptor
    {
        public TaskCompletionSource Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource Continue { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public override async ValueTask<InterceptionResult<DbTransaction>> TransactionStartingAsync(
            DbConnection connection, TransactionStartingEventData eventData, InterceptionResult<DbTransaction> result,
            CancellationToken cancellationToken = default)
        {
            if (Started.TrySetResult())
                await Continue.Task.WaitAsync(cancellationToken);
            return result;
        }
    }

    private static ShiftSwapExecutionService Engine(AppDbContext db, TimeProvider clock)
        => new(db, new ManagerEditLockService(), new NoopWorkflowLogService(),
            new NoopRealtimeNotifier(), new ScheduleVersionCommitService(db), timeProvider: clock);

    private static EmployeeSwapOverdueLifecycle Lifecycle(AppDbContext db, TimeProvider clock)
        => new(db, Engine(db, clock), clock);

    private static Task<ShiftSwapRequestModel> ReadOffer(AppDbContext db, int id)
        => db.ShiftSwapRequests.AsNoTracking().SingleAsync(item => item.Id == id);

    private static async Task<DateOnly> SourceDay(AppDbContext db, SwapFixture fixture)
    {
        var schedule = (await db.Schedules.FindAsync(fixture.SourceSchedule))!;
        var slot = (await db.ScheduleSlots.FindAsync(fixture.SourceSlot))!;
        return new DateOnly(schedule.Year, schedule.Month, slot.DayOfMonth);
    }

    private static DateTimeOffset WarsawTime(DateOnly day)
        => new(TimeZoneInfo.ConvertTimeToUtc(day.ToDateTime(TimeOnly.MinValue),
            TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw")));

    private static ShiftSwapRequestModel OldOffer(SwapFixture fixture, int slotId, DateTimeOffset created)
        => new()
        {
            ScheduleId = fixture.SourceSchedule, ScheduleSlotId = slotId, FromEmployeeId = fixture.Owner,
            OfferedFromTime = "09:00", OfferedToTime = "17:00", CreatedAtUtc = created,
        };

    private static async Task<int> AddSlot(AppDbContext db, SwapFixture fixture, int day)
    {
        var slot = TestDataFactory.CreateDalSlot(fixture.SourceSchedule, day, 1, fixture.Owner, "09:00", "17:00");
        db.Add(slot);
        await db.SaveChangesAsync();
        return slot.Id;
    }

    private static async Task AssertCorrectionBlocked(AppDbContext db, SwapFixture fixture, bool returnSide)
    {
        var result = await CreateCorrection(db, fixture, returnSide);
        var conflict = Assert.IsType<ConflictObjectResult>(result.Result);
        Assert.Equal("pending_swap", Assert.IsType<ProblemDetails>(conflict.Value).Type);
    }

    private static async Task AssertCorrectionCanBeCreated(AppDbContext db, SwapFixture fixture, bool returnSide)
        => Assert.IsType<CreatedAtActionResult>((await CreateCorrection(db, fixture, returnSide)).Result);

    private static Task<ActionResult<ShiftCorrectionRequestDto>> CreateCorrection(
        AppDbContext db, SwapFixture fixture, bool returnSide)
    {
        var employee = returnSide ? fixture.Target : fixture.Owner;
        var controller = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(),
            new NoopWorkflowLogService(), new NoopRealtimeNotifier())
        {
            ControllerContext = EmployeeController(db, employee).ControllerContext,
        };
        return controller.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = returnSide ? fixture.ReturnSchedule : fixture.SourceSchedule,
            ScheduleSlotId = returnSide ? fixture.ReturnSlot : fixture.SourceSlot,
            RequestedFromTime = "09:00", RequestedToTime = "16:30",
        }, default);
    }

    private sealed class TestClock(DateTimeOffset now) : TimeProvider
    {
        public DateTimeOffset Now { get; set; } = now;
        public override DateTimeOffset GetUtcNow() => Now;
    }
}
