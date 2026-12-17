using System.Security.Claims;
using BusinessLogicLayer.Generators;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using WebApi.Auth;
using WebApi.Contracts.Containers.Graphs;
using WebApi.Contracts.Containers.Graphs.Slots;
using WebApi.Controllers;
using WebApi.Services;
using AssignmentStatus = BusinessLogicLayer.Contracts.Enums.SlotStatus;
using Contract = BusinessLogicLayer.Contracts.Models;
using Dal = DataAccessLayer.Models;

namespace GF3.Tests;

public sealed class ScheduleCellLockTests
{
    [Fact]
    public async Task WorkspaceBatchPersistsLocksAndProtectsAssignmentsAndRosterUntilExplicitUnlock()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var container = TestDataFactory.CreateDalContainer();
        var shop = TestDataFactory.CreateDalShop();
        var worker = TestDataFactory.CreateDalEmployee();
        var neighbor = TestDataFactory.CreateDalEmployee("Second", "Worker");
        db.AddRange(container, shop, worker, neighbor);
        await db.SaveChangesAsync();
        var graph = TestDataFactory.CreateDalSchedule(container.Id, shop.Id, "Locks", 2026, 11);
        db.Add(graph);
        await db.SaveChangesAsync();
        var workerRow = new Dal.ScheduleEmployeeModel { ScheduleId = graph.Id, EmployeeId = worker.Id, DisplayOrder = 0 };
        db.AddRange(workerRow, new Dal.ScheduleEmployeeModel { ScheduleId = graph.Id, EmployeeId = neighbor.Id, DisplayOrder = 1 });
        var slot = TestDataFactory.CreateDalSlot(graph.Id, 1, 1, worker.Id, "09:00", "12:00");
        db.Add(slot);
        await db.SaveChangesAsync();
        db.ChangeTracker.Clear();

        var service = UrlopScheduleGuardTests.Container(db);
        var controller = new ContainersController(service, new NoopWorkflowLogService(), new NoopRealtimeNotifier(), db: db)
        {
            ControllerContext = new ControllerContext
            {
                HttpContext = new DefaultHttpContext
                {
                    User = new ClaimsPrincipal(new ClaimsIdentity([new Claim(ClaimTypes.Role, AuthRoles.Manager)], "test"))
                }
            }
        };
        var first = new GraphCellLockDto(worker.Id, 1);
        var empty = new GraphCellLockDto(worker.Id, 2);
        var request = new ReplaceGraphSlotsRequest
        {
            ExpectedAssignments = $"1,{worker.Id},09:00,12:00",
            ExpectedLockedCells = [],
            LockedCells = [first, empty],
            Slots = [new() { EmployeeId = worker.Id, DayOfMonth = 1, SlotNo = 1,
                FromTime = "10:00", ToTime = "12:00", Status = AssignmentStatus.ASSIGNED }],
        };
        request.LockedCells.Add(new(worker.Id, 31));
        Assert.IsType<BadRequestObjectResult>(await controller.ReplaceGraphSlots(container.Id, graph.Id, request, default));
        Assert.Empty(await db.ScheduleCellLocks.ToListAsync());
        Assert.Equal("09:00", (await db.ScheduleSlots.AsNoTracking().SingleAsync()).FromTime);
        request.LockedCells.RemoveAt(2);
        request.LockedCells.Add(first);
        Assert.IsType<BadRequestObjectResult>(await controller.ReplaceGraphSlots(container.Id, graph.Id, request, default));
        request.LockedCells.RemoveAt(2);
        Assert.IsType<OkObjectResult>(await controller.ReplaceGraphSlots(container.Id, graph.Id, request, default));

        await using var reloaded = database.CreateContext();
        Assert.Equal(2, await reloaded.ScheduleCellLocks.CountAsync());
        var saved = Assert.Single(await reloaded.ScheduleSlots.ToListAsync());
        Assert.Equal("10:00", saved.FromTime);
        var working = (await service.GetGraphSlotsAsync(container.Id, graph.Id))!.Single();
        Assert.IsType<ConflictObjectResult>(await controller.ReplaceGraphSlots(container.Id, graph.Id, request, default));

        await Assert.ThrowsAsync<System.ComponentModel.DataAnnotations.ValidationException>(
            () => service.ReplaceGraphSlotsAsync(container.Id, graph.Id, []));
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(
            () => service.DeleteGraphSlotAsync(container.Id, graph.Id, working.Id));
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(
            () => service.RemoveGraphEmployeeAsync(container.Id, graph.Id, workerRow.Id));
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() =>
            service.UpsertGraphCellStyleAsync(container.Id, graph.Id,
                new() { EmployeeId = worker.Id, DayOfMonth = 1, TextColorArgb = -5 }));
        var colors = new DataAccessLayer.Repositories.ScheduleCellStyleRepository(db);
        await Assert.ThrowsAsync<System.ComponentModel.DataAnnotations.ValidationException>(() =>
            colors.ApplyFieldPatchesIfUnchangedAsync(graph.Id, [
                new(neighbor.Id, 1, true, null, -5, false, null, null),
                new(worker.Id, 2, true, null, -5, false, null, null),
            ]));
        Assert.Empty(await db.ScheduleCellStyles.AsNoTracking().ToListAsync());
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() =>
            service.CreateGraphSlotAsync(container.Id, graph.Id, Slot(worker.Id, 2, "09:00", "10:00")));
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() =>
            service.UpdateGraphSlotAsync(container.Id, graph.Id, working.Id, Slot(neighbor.Id, 2, "09:00", "10:00")));
        var neighborSlot = await service.CreateGraphSlotAsync(container.Id, graph.Id, Slot(neighbor.Id, 2, "09:00", "10:00"));
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() =>
            service.UpdateGraphSlotAsync(container.Id, graph.Id, neighborSlot.Id, Slot(worker.Id, 2, "09:00", "10:00")));
        var current = (await service.GetGraphSlotsAsync(container.Id, graph.Id))!;
        await service.ReplaceGraphSlotsAsync(container.Id, graph.Id, current);
        Assert.Contains(await reloaded.ScheduleSlots.AsNoTracking().ToListAsync(), row => row.Id == working.Id);

        request.ExpectedAssignments = string.Join(";", current
            .Select(row => $"{row.DayOfMonth},{row.EmployeeId},{row.FromTime},{row.ToTime}").Order(StringComparer.Ordinal));
        request.ExpectedLockedCells = [first, empty];
        request.LockedCells = [];
        request.Slots = [];
        Assert.IsType<OkObjectResult>(await controller.ReplaceGraphSlots(container.Id, graph.Id, request, default));
        Assert.Empty(await reloaded.ScheduleCellLocks.AsNoTracking().ToListAsync());
        await service.CreateGraphSlotAsync(container.Id, graph.Id, Slot(worker.Id, 2, "09:00", "10:00"));
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(true, false)]
    [InlineData(true, true)]
    public async Task GeneratorsSeedSplitFixedShiftsAndFillOnlyMinuteLevelResidual(bool priorityEngine, bool lockedWorkerIsPriority)
    {
        var schedule = new Contract.ScheduleModel
        {
            Id = 1, Year = 2026, Month = 11, PeoplePerShift = 1, Shift1Time = "09:00 - 15:00", Shift2Time = "",
            MaxHoursPerEmpMonth = 4, MaxConsecutiveDays = 1,
            FixedCells = [new(1, 2, [Slot(1, 2, "09:00", "11:00"), Slot(1, 2, "13:00", "15:00")]), new(1, 3, [])],
        };
        var roster = new Contract.ScheduleEmployeeModel[] { new() { EmployeeId = 1, IsPriority = lockedWorkerIsPriority, MinHoursMonth = 4 },
            new() { EmployeeId = 2, MinHoursMonth = 2 }, new() { EmployeeId = 3, IsPriority = priorityEngine } };
        var availability = new Contract.AvailabilityGroupModel
        {
            Year = 2026, Month = 11,
            Members = roster.Select(employee => new Contract.AvailabilityGroupMemberModel
            {
                EmployeeId = employee.EmployeeId,
                Days = Enumerable.Range(1, 30).Where(day => day != 2 || employee.EmployeeId != 2)
                    .Select(day => new Contract.AvailabilityGroupDayModel
                    { DayOfMonth = day, Kind = BusinessLogicLayer.Contracts.Enums.AvailabilityKind.NONE }).ToList(),
            }).ToList(),
        };
        var legacy = new ScheduleGenerator();
        var result = priorityEngine
            ? await new PriorityScheduleGenerator(legacy).GenerateAsync(schedule, [availability], roster, 4, false, null, default)
            : await legacy.GenerateAsync(schedule, [availability], roster);
        Assert.Equal(new[] { (2, "09:00", "11:00"), (2, "13:00", "15:00") },
            result.Where(slot => slot.EmployeeId == 1).Select(slot => (slot.DayOfMonth, slot.FromTime, slot.ToTime)).Order());
        var residual = Assert.Single(result, slot => slot.DayOfMonth == 2 && slot.EmployeeId == 2);
        Assert.Equal(("11:00", "13:00"), (residual.FromTime, residual.ToTime));
        Assert.DoesNotContain(result, slot => slot.DayOfMonth == 2 && slot.EmployeeId == null);
    }

    [Fact]
    public async Task GenerationRejectsAChangedAuthoritativeLockAssignmentBeforeAnyWrite()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var container = TestDataFactory.CreateDalContainer();
        var shop = TestDataFactory.CreateDalShop();
        var worker = TestDataFactory.CreateDalEmployee();
        db.AddRange(container, shop, worker);
        await db.SaveChangesAsync();
        var graph = TestDataFactory.CreateDalSchedule(container.Id, shop.Id, "Generation race", 2026, 11);
        db.Add(graph);
        await db.SaveChangesAsync();
        db.Add(new Dal.ScheduleEmployeeModel { ScheduleId = graph.Id, EmployeeId = worker.Id, DisplayOrder = 0 });
        db.Add(new Dal.ScheduleCellLockModel { ScheduleId = graph.Id, EmployeeId = worker.Id, DayOfMonth = 2 });
        db.Add(TestDataFactory.CreateDalSlot(graph.Id, 2, 1, worker.Id, "09:00", "12:00"));
        await db.SaveChangesAsync();
        db.ChangeTracker.Clear();

        var gate = new GatedGenerator();
        var service = UrlopScheduleGuardTests.Container(db, gate);
        var generation = service.GenerateGraphAsync(container.Id, graph.Id, overwrite: true, dryRun: false, null);
        await gate.Started.Task.WaitAsync(TimeSpan.FromSeconds(15));
        try
        {
            await using var workflow = database.CreateContext();
            await workflow.ScheduleSlots.ExecuteUpdateAsync(update => update.SetProperty(slot => slot.ToTime, "13:00"));
        }
        finally
        {
            gate.Release.SetResult();
        }
        var error = await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() => generation);
        Assert.Contains("changed", error.Message);
        Assert.Equal("13:00", (await db.ScheduleSlots.AsNoTracking().SingleAsync()).ToTime);
        Assert.Equal(2, (await db.ScheduleCellLocks.AsNoTracking().SingleAsync()).DayOfMonth);

        var preview = (await service.GetGraphByIdAsync(container.Id, graph.Id))!;
        preview.ExpectedLockCoordinates = [(worker.Id, 2)];
        preview.FixedCells = [new(worker.Id, 2, [Slot(worker.Id, 2, "09:00", "12:00")])];
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() =>
            service.GenerateGraphPreviewAsync(container.Id, preview, [new() { EmployeeId = worker.Id }], null));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task AFixedFutureShiftBlocksNewAdjacentWorkInBothEngines(bool priorityEngine)
    {
        var schedule = new Contract.ScheduleModel
        {
            Year = 2026, Month = 11, PeoplePerShift = 1, Shift1Time = "09:00 - 15:00", Shift2Time = "",
            MaxConsecutiveDays = 1, FixedCells = [new(1, 2, [Slot(1, 2, "09:00", "11:00")]), new(1, 4, [])],
        };
        var roster = new Contract.ScheduleEmployeeModel[] { new() { EmployeeId = 1, MinHoursMonth = 8 } };
        var availability = new Contract.AvailabilityGroupModel
        {
            Year = 2026, Month = 11,
            Members = [new() { EmployeeId = 1, Days = Enumerable.Range(6, 25).Select(day =>
                new Contract.AvailabilityGroupDayModel
                { DayOfMonth = day, Kind = BusinessLogicLayer.Contracts.Enums.AvailabilityKind.NONE }).ToList() }],
        };
        var legacy = new ScheduleGenerator();
        var result = priorityEngine
            ? await new PriorityScheduleGenerator(legacy).GenerateAsync(schedule, [availability], roster, 4, false, null, default)
            : await legacy.GenerateAsync(schedule, [availability], roster);
        Assert.Equal(new[] { 2, 5 }, result.Where(slot => slot.EmployeeId == 1).Select(slot => slot.DayOfMonth).Order());
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task OvernightFixedWorkKeepsItsOriginalSlotAndReducesNextDayDemand(bool priorityEngine)
    {
        var schedule = new Contract.ScheduleModel
        {
            Year = 2026, Month = 11, PeoplePerShift = 1, Shift1Time = "01:00 - 05:00", Shift2Time = "",
            FixedCells = [new(1, 1, [Slot(1, 1, "22:00", "03:00")]), new(1, 2, [])],
        };
        var roster = new Contract.ScheduleEmployeeModel[] { new() { EmployeeId = 1 }, new() { EmployeeId = 2 } };
        var engine = new ScheduleGenerator();
        var availability = new Contract.AvailabilityGroupModel
        {
            Year = 2026, Month = 11,
            Members = roster.Select(employee => new Contract.AvailabilityGroupMemberModel
            {
                EmployeeId = employee.EmployeeId,
                Days = Enumerable.Range(1, 30).Where(day => day != 2 || employee.EmployeeId != 2)
                    .Select(day => new Contract.AvailabilityGroupDayModel
                    { DayOfMonth = day, Kind = BusinessLogicLayer.Contracts.Enums.AvailabilityKind.NONE }).ToList(),
            }).ToList(),
        };
        var result = priorityEngine
            ? await new PriorityScheduleGenerator(engine).GenerateAsync(schedule, [availability], roster, 4, false, null, default)
            : await engine.GenerateAsync(schedule, [availability], roster);
        var fixedSlot = Assert.Single(result, slot => slot.EmployeeId == 1);
        Assert.Equal((1, "22:00", "03:00"), (fixedSlot.DayOfMonth, fixedSlot.FromTime, fixedSlot.ToTime));
        var filled = Assert.Single(result, slot => slot.EmployeeId == 2);
        Assert.Equal((2, "03:00", "05:00"), (filled.DayOfMonth, filled.FromTime, filled.ToTime));
        Assert.DoesNotContain(result, slot => slot.DayOfMonth == 2 && slot.EmployeeId == null);
    }

    private sealed class GatedGenerator : IScheduleGenerator
    {
        public TaskCompletionSource Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource Release { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public async Task<IList<Contract.ScheduleSlotModel>> GenerateAsync(Contract.ScheduleModel schedule,
            IEnumerable<Contract.AvailabilityGroupModel> availabilities, IEnumerable<Contract.ScheduleEmployeeModel> employees,
            IProgress<int>? progress = null, CancellationToken ct = default)
        {
            Started.TrySetResult();
            await Release.Task.WaitAsync(ct);
            return await new ScheduleGenerator().GenerateAsync(schedule, availabilities, employees, progress, ct);
        }
    }

    private static Contract.ScheduleSlotModel Slot(int employee, int day, string from, string to) =>
        new() { EmployeeId = employee, DayOfMonth = day, SlotNo = 1, FromTime = from, ToTime = to, Status = AssignmentStatus.ASSIGNED };
}
