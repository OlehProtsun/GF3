using System.Net;
using System.Net.Http.Json;
using System.Security.Claims;
using System.Text.Json;
using BusinessLogicLayer.Common;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using WebApi.Auth;
using WebApi.Contracts.ShiftCorrections;
using WebApi.Controllers;
using WebApi.Realtime;
using WebApi.Services;

namespace GF3.Tests;

public sealed class ShiftCorrectionControllerTests
{
    [Fact]
    public async Task WorkspaceSaveKeepsPendingSlotIdentityAndRejectsAnApprovalRace()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>(
            (await EmployeeController(db, fixture).Create(new()
            {
                ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
                RequestedFromTime = "08:00", RequestedToTime = "12:30",
            }, default)).Result).Value);
        var service = UrlopScheduleGuardTests.Container(db);
        var persisted = (await service.GetGraphSlotsAsync(fixture.ContainerId, fixture.ScheduleId))!;
        var morning = persisted.Single(slot => slot.Id == fixture.MorningSlotId);
        var neighbor = persisted.Single(slot => slot.Id == fixture.AfternoonSlotId);
        var originalFrom = morning.FromTime;
        morning.FromTime = "08:15";
        await Assert.ThrowsAsync<System.ComponentModel.DataAnnotations.ValidationException>(() =>
            service.ReplaceGraphSlotsAsync(fixture.ContainerId, fixture.ScheduleId, persisted));
        morning.FromTime = originalFrom;
        persisted.Add(new BusinessLogicLayer.Contracts.Models.ScheduleSlotModel
        {
            ScheduleId = fixture.ScheduleId, DayOfMonth = 15, SlotNo = 1, EmployeeId = neighbor.EmployeeId,
            FromTime = neighbor.FromTime, ToTime = neighbor.ToTime, Status = neighbor.Status,
        });

        await service.ReplaceGraphSlotsAsync(fixture.ContainerId, fixture.ScheduleId, persisted);
        var afterSave = (await service.GetGraphSlotsAsync(fixture.ContainerId, fixture.ScheduleId))!;
        Assert.Contains(afterSave, slot => slot.DayOfMonth == 15 && slot.EmployeeId == neighbor.EmployeeId);
        Assert.Equal("12:00", afterSave.Single(slot => slot.Id == fixture.MorningSlotId).ToTime);
        Assert.Equal(ShiftCorrectionStatus.Pending, (await db.ShiftCorrectionRequests.SingleAsync()).Status);

        var employeeRow = await db.ScheduleEmployees.AsNoTracking().SingleAsync();
        await Assert.ThrowsAsync<BusinessLogicLayer.Common.ValidationException>(() =>
            service.UpdateGraphEmployeeAsync(fixture.ContainerId, fixture.ScheduleId, employeeRow.Id,
                new() { EmployeeId = fixture.EmployeeId + 1 }));
        var day = afterSave.Single(slot => slot.Id == fixture.MorningSlotId).DayOfMonth;
        db.ScheduleCellLocks.Add(new ScheduleCellLockModel
        {
            ScheduleId = fixture.ScheduleId, EmployeeId = fixture.EmployeeId, DayOfMonth = day
        });
        await db.SaveChangesAsync();
        var manager = ManagerController(db, fixture);
        var locked = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(
            (await manager.GetGraphRequest(fixture.ContainerId, fixture.ScheduleId, created.Id, default)).Result).Value);
        Assert.True(locked.IsCellLocked);
        Assert.IsType<ConflictObjectResult>((await manager.Approve(fixture.ContainerId,
            fixture.ScheduleId, created.Id, new(), default)).Result);
        Assert.IsType<ConflictObjectResult>((await manager.Reject(fixture.ContainerId,
            fixture.ScheduleId, created.Id, default)).Result);
        Assert.Equal(ShiftCorrectionStatus.Pending, (await db.ShiftCorrectionRequests.AsNoTracking().SingleAsync()).Status);
        Assert.Equal("12:00", (await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == fixture.MorningSlotId)).ToTime);
        Assert.Equal(day, (await db.ScheduleCellLocks.AsNoTracking().SingleAsync()).DayOfMonth);
        db.ScheduleCellLocks.Remove(await db.ScheduleCellLocks.SingleAsync());
        await db.SaveChangesAsync();
        Assert.IsType<OkObjectResult>((await manager.Approve(fixture.ContainerId,
            fixture.ScheduleId, created.Id, new(), default)).Result);
        var stale = new WebApi.Contracts.Containers.Graphs.Slots.ReplaceGraphSlotsRequest
        {
            ExpectedAssignments = string.Join(";", afterSave.Where(slot => slot.EmployeeId.HasValue)
                .Select(slot => FormattableString.Invariant($"{slot.DayOfMonth},{slot.EmployeeId},{slot.FromTime},{slot.ToTime}"))
                .Order(StringComparer.Ordinal)),
            Slots = afterSave.Select(slot => new WebApi.Contracts.Containers.Graphs.Slots.CreateGraphSlotRequest
            {
                DayOfMonth = slot.DayOfMonth, SlotNo = slot.SlotNo, EmployeeId = slot.EmployeeId,
                FromTime = slot.FromTime, ToTime = slot.ToTime, Status = slot.Status,
            }).ToList(),
        };
        var controller = new ContainersController(service, new NoopWorkflowLogService(), new NoopRealtimeNotifier(), db: db);
        SetManagerUser(controller, fixture.ManagerId);
        Assert.IsType<ConflictObjectResult>(await controller.ReplaceGraphSlots(
            fixture.ContainerId, fixture.ScheduleId, stale, default));
        Assert.Equal("12:30", (await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == fixture.MorningSlotId)).ToTime);
    }

    [Fact]
    public async Task CancellationMigrationPreservesHistoryAndPendingIndexes()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        const string previous = "20261126180000_AddManagerNoteEditSessions";
        await db.Database.GetService<IMigrator>().MigrateAsync(previous);
        var date = DateTimeOffset.UtcNow;
        await InsertLegacyAsync(13, "Pending", null);
        await InsertLegacyAsync(14, "Approved", date);
        await InsertLegacyAsync(15, "Rejected", date);
        await db.Database.MigrateAsync();
        var history = await db.ShiftCorrectionRequests.AsNoTracking().OrderBy(row => row.DayOfMonth).ToListAsync();
        Assert.Equal(new[] { ShiftCorrectionStatus.Pending, ShiftCorrectionStatus.Approved, ShiftCorrectionStatus.Rejected },
            history.Select(row => row.Status));
        Assert.All(history, row => Assert.Null(row.CancelledAtUtc));
        Assert.Equal(date, history[1].ReviewedAtUtc);
        Assert.Equal(date, history[2].ReviewedAtUtc);
        var indexes = await db.Database.SqlQueryRaw<string>("""
            SELECT sql AS Value FROM sqlite_master WHERE name IN ('ux_shift_correction_pending_slot','ux_shift_correction_pending_day_off')
            """).ToListAsync();
        Assert.Equal(2, indexes.Count);
        Assert.All(indexes, definition => Assert.Contains("status = 'Pending'", definition));

        var intruder = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(intruder, fixture.EmployeeId + 100);
        Assert.IsType<NotFoundResult>((await intruder.Cancel(history[0].Id, default)).Result);
        var employee = EmployeeController(db, fixture);
        var cancelled = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(
            (await employee.Cancel(history[0].Id, default)).Result).Value);
        Assert.Equal("cancelled", cancelled.Status);
        Assert.NotNull(cancelled.CancelledAtUtc);
        Assert.Null(cancelled.ReviewedAtUtc);
        Assert.IsType<ConflictObjectResult>((await employee.Cancel(history[0].Id, default)).Result);
        Assert.IsType<CreatedAtActionResult>((await employee.Create(new()
        {
            ScheduleId = fixture.ScheduleId, DayOfMonth = 13, RequestedFromTime = "08:00", RequestedToTime = "12:00",
        }, default)).Result);
        Assert.Empty(await db.ScheduleVersions.ToListAsync());
        await db.Database.GetService<IMigrator>().MigrateAsync(previous);
        await db.Database.MigrateAsync();
        Assert.Equal(4, await db.ShiftCorrectionRequests.CountAsync());

        Task<int> InsertLegacyAsync(int day, string status, DateTimeOffset? reviewed) =>
            db.Database.ExecuteSqlInterpolatedAsync($"""
                INSERT INTO shift_correction_request (schedule_id, employee_id, day_of_month, status,
                    requested_from_time, requested_to_time, created_at_utc, reviewed_at_utc)
                VALUES ({fixture.ScheduleId}, {fixture.EmployeeId}, {day}, {status}, '08:00', '12:00', {date}, {reviewed})
                """);
    }

    [Fact]
    public void EnrollmentAddsOnlyMissingEmployeesAfterTheLargestDisplayOrder()
    {
        var schedule = new ScheduleModel { Id = 19 };
        ScheduleEmployeeEnrollment.Ensure(schedule, 3);
        var original = Assert.Single(schedule.Employees);
        Assert.Equal((19, 3, 0), (original.ScheduleId, original.EmployeeId, original.DisplayOrder));
        original.DisplayOrder = 7;
        schedule.Employees.Add(new ScheduleEmployeeModel { ScheduleId = 19, EmployeeId = 5, DisplayOrder = 11 });
        ScheduleEmployeeEnrollment.Ensure(schedule, 3);
        ScheduleEmployeeEnrollment.Ensure(schedule, 8);
        ScheduleEmployeeEnrollment.Ensure(schedule, 8);
        Assert.Equal(new[] { (3, 7), (5, 11), (8, 12) }, schedule.Employees.Select(row => (row.EmployeeId, row.DisplayOrder)));
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(false, true)]
    [InlineData(true, false)]
    [InlineData(true, true)]
    public async Task Comment_RoundTripsThroughBothReadersAndReview(bool dayOff, bool reject)
    {
        const string comment = "Zażółć 🌙\n  Другий рядок <strong>literal</strong>";
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var createContext = database.CreateContext();
        var fixture = await SeedAsync(createContext);
        var createdResult = await EmployeeController(createContext, fixture).Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId,
            ScheduleSlotId = dayOff ? null : fixture.MorningSlotId,
            DayOfMonth = dayOff ? 13 : null,
            RequestedFromTime = "08:00",
            RequestedToTime = "12:30",
            Comment = " \r\n" + comment + "  ",
        }, default);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>(createdResult.Result).Value);
        Assert.Equal(comment, created.Comment);

        await using var reviewContext = database.CreateContext();
        var employee = EmployeeController(reviewContext, fixture);
        var manager = ManagerController(reviewContext, fixture);
        var mine = await employee.GetMine(default);
        var graph = await manager.GetGraphRequests(fixture.ContainerId, fixture.ScheduleId, default);
        var exact = await manager.GetGraphRequest(fixture.ContainerId, fixture.ScheduleId, created.Id, default);
        Assert.Equal(comment, Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(exact.Result).Value).Comment);
        Assert.IsType<NotFoundResult>((await manager.GetGraphRequest(fixture.ContainerId + 1, fixture.ScheduleId, created.Id, default)).Result);
        Assert.IsType<NotFoundResult>((await manager.GetGraphRequest(fixture.ContainerId, fixture.ScheduleId + 1, created.Id, default)).Result);
        Assert.IsType<NotFoundResult>((await manager.GetGraphRequest(fixture.ContainerId, fixture.ScheduleId, created.Id + 1, default)).Result);
        Assert.Equal(comment, Assert.Single(Assert.IsAssignableFrom<IEnumerable<ShiftCorrectionRequestDto>>(
            Assert.IsType<OkObjectResult>(mine.Result).Value)).Comment);
        Assert.Equal(comment, Assert.Single(Assert.IsAssignableFrom<IEnumerable<ShiftCorrectionRequestDto>>(
            Assert.IsType<OkObjectResult>(graph.Result).Value)).Comment);

        var review = reject ? await manager.Reject(fixture.ContainerId, fixture.ScheduleId, created.Id, default)
            : await manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new ApproveShiftCorrectionRequest(), default);
        var reviewed = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(review.Result).Value);
        Assert.Equal(reject ? "rejected" : "approved", reviewed.Status);
        Assert.Equal(comment, reviewed.Comment);
        await using var persisted = database.CreateContext();
        Assert.Equal(comment, (await persisted.ShiftCorrectionRequests.SingleAsync()).Comment);
    }

    [Theory]
    [InlineData(null)]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(1000)]
    public async Task Comment_AcceptsBoundariesAndNormalizesEmptyText(int? length)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var expected = length is > 0 ? new string('ż', length.Value) : null;
        var response = await EmployeeController(db, fixture).Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId,
            DayOfMonth = 13,
            RequestedFromTime = "08:00",
            RequestedToTime = "16:00",
            Comment = length == 0 ? "  \n\t " : expected,
        }, default);
        Assert.Equal(expected, Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>(response.Result).Value).Comment);
        await using var persisted = database.CreateContext();
        Assert.Equal(expected, (await persisted.ShiftCorrectionRequests.SingleAsync()).Comment);
    }

    [Fact]
    public async Task Comment_OverlongHttpRequestReturns400AndOmittedCommentStillCreatesRequest()
    {
        await using var host = await ManagerWorkspaceTestHost.CreateAsync();
        ScheduleSlotModel slot;
        await using (var setup = host.Database.CreateContext())
        {
            var schedule = await setup.Schedules.SingleAsync();
            var employee = await setup.Employees.SingleAsync();
            schedule.PublicationStatus = SchedulePublicationStatus.Public;
            setup.ScheduleEmployees.Add(new ScheduleEmployeeModel { ScheduleId = schedule.Id, EmployeeId = employee.Id });
            slot = TestDataFactory.CreateDalSlot(schedule.Id, 12, 1, employee.Id, "08:00", "12:00");
            setup.ScheduleSlots.Add(slot);
            await setup.SaveChangesAsync();
        }
        await host.Login("employee");
        var invalid = await host.Client.PostAsJsonAsync("/api/employee-shift-corrections", new
        {
            slot.ScheduleId,
            ScheduleSlotId = slot.Id,
            RequestedFromTime = "08:00",
            RequestedToTime = "12:30",
            Comment = string.Concat(Enumerable.Repeat("🌙", 501)),
        });
        Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        var error = await invalid.Content.ReadFromJsonAsync<JsonElement>();
        Assert.True(error.GetProperty("errors").TryGetProperty(nameof(CreateShiftCorrectionRequest.Comment), out _));
        await using (var rejected = host.Database.CreateContext())
            Assert.Empty(await rejected.ShiftCorrectionRequests.ToListAsync());
        var valid = await host.Client.PostAsJsonAsync("/api/employee-shift-corrections", new
        {
            slot.ScheduleId,
            ScheduleSlotId = slot.Id,
            RequestedFromTime = "08:00",
            RequestedToTime = "12:30",
        });
        Assert.Equal(HttpStatusCode.Created, valid.StatusCode);
        var created = await valid.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(JsonValueKind.Null, created.GetProperty("comment").ValueKind);
        var id = created.GetProperty("id").GetInt32();
        var route = $"/api/containers/1/graphs/{slot.ScheduleId}/shift-corrections/{id}";
        Assert.Equal(HttpStatusCode.Forbidden, (await host.Client.GetAsync(route)).StatusCode);
        host.Bearer(null);
        Assert.Equal(HttpStatusCode.Unauthorized, (await host.Client.GetAsync(route)).StatusCode);
        await host.Login("manager");
        await host.Exchange("pc");
        using var detail = await host.Client.GetAsync(route);
        Assert.Equal(HttpStatusCode.OK, detail.StatusCode);
        Assert.True(detail.Headers.CacheControl?.NoStore);
        Assert.Equal(HttpStatusCode.NotFound, (await host.Client.GetAsync($"{route}0")).StatusCode);
    }

    [Fact]
    public async Task Comment_MigrationKeepsPriorRowsReadable()
    {
        await using var workspace = await SqliteTestDatabase.CreateAsync();
        var options = new DbContextOptionsBuilder<AppDbContext>()
            .UseSqlite($"Data Source={Path.Combine(workspace.RootPath, "upgrade.db")}")
            .Options;
        await using (var old = new AppDbContext(options))
        {
            await old.GetService<IMigrator>().MigrateAsync("20261101190152_AddDayOffShiftCorrectionRequests");
            var fixture = await SeedAsync(old);
            await old.Database.ExecuteSqlInterpolatedAsync($"""
                INSERT INTO shift_correction_request
                    (schedule_id, day_of_month, employee_id, requested_from_time, requested_to_time, status, created_at_utc)
                VALUES ({fixture.ScheduleId}, 13, {fixture.EmployeeId}, '08:00', '16:00', 'Pending', {DateTimeOffset.UtcNow});
                """);
        }

        await using var upgraded = new AppDbContext(options);
        await upgraded.Database.MigrateAsync();
        var legacy = await upgraded.ShiftCorrectionRequests.AsNoTracking().SingleAsync();
        Assert.Equal(13, legacy.DayOfMonth);
        Assert.Equal(("08:00", "16:00"), (legacy.RequestedFromTime, legacy.RequestedToTime));
        Assert.Null(legacy.Comment);
    }

    [Theory]
    [InlineData(2026, 2, 28, true)]
    [InlineData(2028, 2, 29, true)]
    [InlineData(2026, 4, 30, true)]
    [InlineData(2026, 12, 31, true)]
    [InlineData(2026, 2, 29, false)]
    [InlineData(2026, 4, 31, false)]
    [InlineData(2026, 12, 0, false)]
    [InlineData(2026, 12, 32, false)]
    public async Task DayOff_ValidatesCalendar_AndCreatesOnlyPendingSnapshot(int year, int month, int day, bool valid)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var schedule = await db.Schedules.SingleAsync();
        schedule.Year = year; schedule.Month = month;
        await db.SaveChangesAsync();
        var employee = EmployeeController(db, fixture);
        var input = new CreateShiftCorrectionRequest { ScheduleId = fixture.ScheduleId, DayOfMonth = day,
            RequestedFromTime = "08:15", RequestedToTime = "16:45" };
        if (!valid)
        {
            await Assert.ThrowsAsync<ValidationException>(() => employee.Create(input, default));
            Assert.Empty(await db.ShiftCorrectionRequests.ToListAsync());
        }
        else
        {
            var dto = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(input, default)).Result).Value);
            Assert.True(dto.IsDayOffRequest);
            Assert.Null(dto.ScheduleSlotId); Assert.Null(dto.OriginalFromTime); Assert.Null(dto.OriginalToTime);
            Assert.Equal("pending", dto.Status); Assert.Equal(day, dto.DayOfMonth);
            var stored = await db.ShiftCorrectionRequests.SingleAsync();
            Assert.Null(stored.OriginalFromTime); Assert.Null(stored.OriginalToTime); Assert.Null(stored.ScheduleSlotId);
            await Assert.ThrowsAsync<ValidationException>(() => employee.Create(input, default));
            Assert.Single(await db.ShiftCorrectionRequests.ToListAsync());
        }
        Assert.Equal(2, await db.ScheduleSlots.CountAsync());
        Assert.Null((await db.ScheduleCellStyles.SingleAsync()).BackgroundColorArgb);
    }

    [Theory]
    [InlineData("both")]
    [InlineData("neither")]
    [InlineData("bad-time")]
    [InlineData("equal")]
    [InlineData("reverse")]
    [InlineData("private")]
    [InlineData("deleted")]
    [InlineData("locked")]
    [InlineData("own-workday")]
    [InlineData("foreign-overlap")]
    [InlineData("pending-correction")]
    public async Task DayOff_CreateRejectsIneligibleRequestsWithoutScheduleWrites(string scenario)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var schedule = await db.Schedules.SingleAsync();
        var locks = new ManagerEditLockService();
        if (scenario == "private") schedule.PublicationStatus = SchedulePublicationStatus.Private;
        if (scenario == "deleted") (await db.Employees.SingleAsync()).IsDeleted = true;
        if (scenario == "foreign-overlap")
        {
            var container = TestDataFactory.CreateDalContainer("Other");
            var shop = TestDataFactory.CreateDalShop("Other"); db.AddRange(container, shop); await db.SaveChangesAsync();
            var other = TestDataFactory.CreateDalSchedule(container.Id, shop.Id, year: 2026, month: 8);
            other.PublicationStatus = SchedulePublicationStatus.Public; db.Add(other); await db.SaveChangesAsync();
            db.Add(TestDataFactory.CreateDalSlot(other.Id, 13, 1, fixture.EmployeeId, "15:00", "20:00"));
        }
        if (scenario == "pending-correction") db.Add(new ShiftCorrectionRequestModel {
            ScheduleId = fixture.ScheduleId, EmployeeId = fixture.EmployeeId, DayOfMonth = 13,
            ScheduleSlotId = fixture.MorningSlotId, OriginalFromTime = "08:00", OriginalToTime = "12:00",
            RequestedFromTime = "08:00", RequestedToTime = "12:30", CreatedAtUtc = DateTimeOffset.UtcNow });
        await db.SaveChangesAsync();
        if (scenario == "locked") locks.SetLocks("lock-test", fixture.ManagerId, "Manager",
            [ManagerEditLockTargets.Schedule(fixture.ContainerId, fixture.ScheduleId)]);
        var employee = EmployeeController(db, fixture, locks);
        var beforeSlots = await db.ScheduleSlots.CountAsync();
        var input = new CreateShiftCorrectionRequest {
            ScheduleId = fixture.ScheduleId, DayOfMonth = scenario == "neither" ? null : scenario == "own-workday" ? 12 : 13,
            ScheduleSlotId = scenario == "both" ? fixture.MorningSlotId : null,
            RequestedFromTime = scenario == "bad-time" ? "25:00" : "08:00",
            RequestedToTime = scenario == "equal" ? "08:00" : scenario == "reverse" ? "07:00" : "16:00",
        };
        if (scenario == "locked")
        {
            var conflict = Assert.IsType<ConflictObjectResult>((await employee.Create(input, default)).Result);
            Assert.Equal("edit_lock_conflict", Assert.IsType<ProblemDetails>(conflict.Value).Type);
        }
        else await Assert.ThrowsAsync<ValidationException>(() => employee.Create(input, default));
        Assert.Equal(beforeSlots, await db.ScheduleSlots.CountAsync());
        Assert.Null((await db.ScheduleCellStyles.SingleAsync()).BackgroundColorArgb);
        Assert.Equal(scenario == "pending-correction" ? 1 : 0, await db.ShiftCorrectionRequests.CountAsync());
    }

    [Theory]
    [InlineData(false, "enrolled")]
    [InlineData(true, "enrolled")]
    [InlineData(false, "never-enrolled")]
    [InlineData(true, "never-enrolled")]
    [InlineData(false, "removed-after-submission")]
    public async Task DayOff_ReviewPreservesOriginAndOnlyApprovalCreatesAssignedSlot(bool reject, string membership)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var assignment = await db.ScheduleEmployees.SingleAsync();
        assignment.DisplayOrder = 7;
        if (membership == "never-enrolled") db.Remove(assignment);
        db.Add(TestDataFactory.CreateDalSlot(fixture.ScheduleId, 13, 7, null, "08:00", "16:00"));
        await db.SaveChangesAsync();
        var created = await CreateDayOffAsync(db, fixture);
        Assert.Equal(3, await db.ScheduleSlots.CountAsync());
        Assert.Equal(membership == "never-enrolled" ? 0 : 1, await db.ScheduleEmployees.CountAsync());
        if (membership == "removed-after-submission")
        {
            db.Remove(assignment);
            await db.SaveChangesAsync();
        }
        await using var reviewDb = database.CreateContext();
        var manager = ManagerController(reviewDb, fixture);
        var result = reject ? await manager.Reject(fixture.ContainerId, fixture.ScheduleId, created.Id, default)
            : await manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id,
                new ApproveShiftCorrectionRequest { HighlightColor = "#DBEAFE" }, default);
        var dto = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(result.Result).Value);
        Assert.True(dto.IsDayOffRequest); Assert.Null(dto.OriginalFromTime); Assert.Null(dto.OriginalToTime);
        Assert.Equal(reject ? "rejected" : "approved", dto.Status);
        Assert.NotNull(dto.ReviewedAtUtc); Assert.Equal("Ada Manager", dto.ReviewedByManagerName);
        var stored = await db.ShiftCorrectionRequests.AsNoTracking().SingleAsync();
        Assert.Equal(fixture.ManagerId, stored.ReviewedByManagerId);
        var roster = await db.ScheduleEmployees.AsNoTracking().ToListAsync();
        if (reject && membership == "never-enrolled") Assert.Empty(roster);
        else
        {
            var member = Assert.Single(roster);
            Assert.Equal(fixture.EmployeeId, member.EmployeeId);
            Assert.Equal(membership == "enrolled" ? 7 : 0, member.DisplayOrder);
        }
        if (reject)
        {
            Assert.Null(dto.ScheduleSlotId); Assert.Equal(3, await db.ScheduleSlots.CountAsync());
            Assert.Single(await db.ScheduleCellStyles.ToListAsync());
        }
        else
        {
            var slot = await db.ScheduleSlots.SingleAsync(item => item.Id == dto.ScheduleSlotId);
            Assert.Equal(SlotStatus.ASSIGNED, slot.Status); Assert.Equal(8, slot.SlotNo);
            Assert.Equal(fixture.EmployeeId, slot.EmployeeId); Assert.Equal(("08:00", "16:00"), (slot.FromTime, slot.ToTime));
            Assert.Equal(4, await db.ScheduleSlots.CountAsync());
            Assert.Equal(unchecked((int)0xFFDBEAFE), (await db.ScheduleCellStyles.SingleAsync(item => item.DayOfMonth == 13)).BackgroundColorArgb);
        }
        await Assert.ThrowsAsync<ValidationException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default));
        await Assert.ThrowsAsync<ValidationException>(() => manager.Reject(fixture.ContainerId, fixture.ScheduleId, created.Id, default));
        var listed = Assert.IsAssignableFrom<IEnumerable<ShiftCorrectionRequestDto>>(Assert.IsType<OkObjectResult>((await EmployeeController(db, fixture).GetMine(default)).Result).Value);
        Assert.True(Assert.Single(listed).IsDayOffRequest);
    }

    [Theory]
    [InlineData("15:00", "21:00", true)]
    [InlineData("06:00", "09:00", true)]
    [InlineData("08:00", "12:00", false)]
    [InlineData("14:00", "21:00", false)]
    [InlineData("09:00", "15:00", false)]
    [InlineData("10:00", "11:00", false)]
    [InlineData("15:00", "22:00", false)]
    public async Task AddShift_ChecksEveryPublishedAssignmentAndAllowsAdjacentTimes(
        string from, string to, bool allowed)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        await AddOtherScheduleAsync(db, fixture, "09:00", 2026, 8, day: 13, to: "15:00", shopName: "F27");
        await AddOtherScheduleAsync(db, fixture, "21:00", 2026, 8, day: 13, to: "23:00", shopName: "F36");
        var employee = EmployeeController(db, fixture);

        Task<ActionResult<ShiftCorrectionRequestDto>> Create() => employee.Create(new()
        {
            ScheduleId = fixture.ScheduleId, DayOfMonth = 13, RequestedFromTime = from, RequestedToTime = to,
        }, default);

        if (!allowed)
        {
            var error = await Assert.ThrowsAsync<ValidationException>(Create);
            Assert.Contains("overlap another period", error.Message);
            Assert.Empty(await db.ShiftCorrectionRequests.ToListAsync());
            return;
        }

        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await Create()).Result).Value);
        Assert.Equal("addShift", created.RequestType);
        await using var reviewDb = database.CreateContext();
        var approved = await ManagerController(reviewDb, fixture).Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default);
        Assert.IsType<OkObjectResult>(approved.Result);
        var added = await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.ScheduleId == fixture.ScheduleId && slot.DayOfMonth == 13);
        Assert.Equal((from, to), (added.FromTime, added.ToTime));
        Assert.Equal(fixture.EmployeeId, added.EmployeeId);
    }

    [Fact]
    public async Task AddShift_ConcurrentCrossScheduleReviewCannotOverlapAnAdjustedShift()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var seed = database.CreateContext();
        var fixture = await SeedAsync(seed);
        await AddOtherScheduleAsync(seed, fixture, "09:00", 2026, 8, day: 13, to: "15:00", shopName: "F27");
        var otherSlot = await seed.ScheduleSlots.SingleAsync(slot => slot.ScheduleId != fixture.ScheduleId);
        seed.Add(new ScheduleEmployeeModel { ScheduleId = otherSlot.ScheduleId, EmployeeId = fixture.EmployeeId });
        await seed.SaveChangesAsync();

        var added = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await EmployeeController(seed, fixture)
            .Create(new()
            {
                ScheduleId = fixture.ScheduleId, DayOfMonth = 13,
                RequestedFromTime = "15:00", RequestedToTime = "21:00",
            }, default)).Result).Value);
        // Submit the adjustment after the add, as the adjustment path permits pending requests in other schedules.
        var adjusted = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await EmployeeController(seed, fixture)
            .Create(new()
            {
                ScheduleId = otherSlot.ScheduleId, ScheduleSlotId = otherSlot.Id,
                RequestedFromTime = "09:00", RequestedToTime = "17:00",
            }, default)).Result).Value);

        var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        async Task<bool> Approve(ShiftCorrectionRequestDto request)
        {
            await using var db = database.CreateContext();
            await start.Task;
            try
            {
                var response = await ManagerController(db, fixture).Approve(request.ContainerId, request.ScheduleId, request.Id, new(), default);
                Assert.True(response.Result is OkObjectResult or ConflictObjectResult);
                return response.Result is OkObjectResult;
            }
            catch (ValidationException error)
            {
                Assert.True(error.Message.Contains("overlap another period", StringComparison.Ordinal) ||
                    error.Message.Contains("pending correction request", StringComparison.Ordinal));
                return false;
            }
        }

        var addReview = Approve(added);
        var adjustReview = Approve(adjusted);
        start.SetResult();
        Assert.Single(await Task.WhenAll(addReview, adjustReview), approved => approved);
        var shifts = await seed.ScheduleSlots.AsNoTracking().Where(slot => slot.DayOfMonth == 13)
            .OrderBy(slot => slot.FromTime).ToListAsync();
        Assert.Equal(1, await seed.ShiftCorrectionRequests.CountAsync(request => request.Status == ShiftCorrectionStatus.Approved));
        Assert.DoesNotContain(shifts.Zip(shifts.Skip(1)), pair =>
            string.CompareOrdinal(pair.First.ToTime, pair.Second.FromTime) > 0);
    }

    [Theory]
    [InlineData("own-assignment")]
    [InlineData("foreign-assignment")]
    [InlineData("private")]
    [InlineData("deleted")]
    [InlineData("invalid-day")]
    public async Task DayOff_ApprovalRevalidatesState_AndRollsBackAllWrites(string scenario)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var created = await CreateDayOffAsync(db, fixture);
        if (scenario == "own-assignment") db.Add(TestDataFactory.CreateDalSlot(fixture.ScheduleId, 13, 1, fixture.EmployeeId, "19:00", "22:00"));
        if (scenario == "foreign-assignment")
        {
            await AddOtherScheduleAsync(db, fixture, "12:00", 2026, 8);
            (await db.ScheduleSlots.SingleAsync(slot => slot.ScheduleId != fixture.ScheduleId)).DayOfMonth = 13;
        }
        if (scenario == "private") (await db.Schedules.SingleAsync()).PublicationStatus = SchedulePublicationStatus.Private;
        if (scenario == "deleted") (await db.Employees.SingleAsync()).IsDeleted = true;
        if (scenario == "invalid-day")
        {
            (await db.ShiftCorrectionRequests.SingleAsync()).DayOfMonth = 31;
            (await db.Schedules.SingleAsync()).Month = 2;
        }
        await db.SaveChangesAsync(); db.ChangeTracker.Clear();
        var count = await db.ScheduleSlots.CountAsync();
        await Assert.ThrowsAsync<ValidationException>(() => ManagerController(db, fixture).Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default));
        db.ChangeTracker.Clear();
        Assert.Equal(count, await db.ScheduleSlots.CountAsync());
        var pending = await db.ShiftCorrectionRequests.SingleAsync();
        Assert.Equal(ShiftCorrectionStatus.Pending, pending.Status); Assert.Null(pending.ScheduleSlotId); Assert.Null(pending.ReviewedAtUtc);
        Assert.Single(await db.ScheduleCellStyles.ToListAsync()); Assert.False(await db.ManagerShiftCorrectionSettings.AnyAsync());
    }

    [Fact]
    public async Task DayOff_FinalSaveFailureRollsBackMembershipAndIntermediateSlot()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        db.Remove(await db.ScheduleEmployees.SingleAsync());
        await db.SaveChangesAsync();
        var created = await CreateDayOffAsync(db, fixture);
        await db.Database.ExecuteSqlRawAsync("""
            CREATE TRIGGER reject_correction_save BEFORE UPDATE ON shift_correction_request
            WHEN NEW.status = 'Approved' BEGIN SELECT RAISE(ABORT, 'test final correction save failure'); END
            """);

        await using var review = database.CreateContext();
        await Assert.ThrowsAsync<DbUpdateException>(() => ManagerController(review, fixture)
            .Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), default));

        Assert.Empty(await db.ScheduleEmployees.ToListAsync());
        Assert.Equal(2, await db.ScheduleSlots.CountAsync());
        Assert.Single(await db.ScheduleCellStyles.ToListAsync());
        Assert.Empty(await db.ManagerShiftCorrectionSettings.ToListAsync());
        var pending = await db.ShiftCorrectionRequests.AsNoTracking().SingleAsync();
        Assert.Equal(ShiftCorrectionStatus.Pending, pending.Status);
        Assert.Null(pending.ScheduleSlotId);
    }

    [Fact]
    public async Task DayOff_ConcurrentSubmissionsAndReviewsProduceOneRequestAndOneSlot()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var seed = database.CreateContext();
        var fixture = await SeedAsync(seed);
        seed.Remove(await seed.ScheduleEmployees.SingleAsync());
        await seed.SaveChangesAsync();
        var ready = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        async Task<bool> Submit()
        {
            await ready.Task;
            await using var db = database.CreateContext();
            try
            {
                var result = await EmployeeController(db, fixture).Create(new() { ScheduleId = fixture.ScheduleId, DayOfMonth = 13,
                    RequestedFromTime = "08:00", RequestedToTime = "16:00" }, default);
                Assert.IsType<CreatedAtActionResult>(result.Result);
                return true;
            }
            catch (ValidationException error)
            {
                Assert.Contains("pending", error.Message, StringComparison.OrdinalIgnoreCase);
                return false;
            }
        }
        var attemptOne = Submit();
        var attemptTwo = Submit();
        ready.SetResult();
        var submissions = await Task.WhenAll(attemptOne, attemptTwo);
        Assert.Single(submissions, success => success);
        seed.ChangeTracker.Clear();
        var request = await seed.ShiftCorrectionRequests.SingleAsync();
        var secondManager = new ManagerAccountModel
        {
            Username = "second-reviewer", DisplayName = "Second reviewer", PasswordHash = "synthetic",
            PasswordUpdatedAtUtc = DateTimeOffset.UtcNow, CreatedAtUtc = DateTimeOffset.UtcNow, UpdatedAtUtc = DateTimeOffset.UtcNow,
        };
        seed.Add(secondManager);
        await seed.SaveChangesAsync();
        async Task<bool> Approve(int managerId)
        {
            await using var db = database.CreateContext();
            try { return (await ManagerController(db, fixture with { ManagerId = managerId }).Approve(fixture.ContainerId, fixture.ScheduleId, request.Id, new(), default)).Result is OkObjectResult; }
            catch (ValidationException) { return false; }
        }
        var approvals = await Task.WhenAll(Task.Run(() => Approve(fixture.ManagerId)), Task.Run(() => Approve(secondManager.Id)));
        Assert.Single(approvals, success => success);
        Assert.Equal(fixture.EmployeeId, (await seed.ScheduleEmployees.SingleAsync()).EmployeeId);
        Assert.Equal(3, await seed.ScheduleSlots.CountAsync());
        Assert.Single(await seed.ScheduleSlots.Where(slot => slot.DayOfMonth == 13).ToListAsync());
        Assert.Single(await seed.ScheduleCellStyles.Where(style => style.DayOfMonth == 13).ToListAsync());
    }

    [Theory]
    [InlineData("15:00", true)]
    [InlineData("18:00", false)]
    public async Task DayOff_OnlyOverlappingPendingCorrectionsInOtherSchedulesBlockSubmission(string from, bool rejects)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var schedule = await db.Schedules.SingleAsync();
        var other = TestDataFactory.CreateDalSchedule(fixture.ContainerId, schedule.ShopId, year: 2026, month: 8);
        other.PublicationStatus = SchedulePublicationStatus.Public;
        db.Add(other); await db.SaveChangesAsync();
        db.Add(new ShiftCorrectionRequestModel
        {
            ScheduleId = other.Id, EmployeeId = fixture.EmployeeId, DayOfMonth = 13,
            RequestedFromTime = from, RequestedToTime = "20:00", CreatedAtUtc = DateTimeOffset.UtcNow,
        });
        await db.SaveChangesAsync();
        if (rejects) await Assert.ThrowsAsync<ValidationException>(() => CreateDayOffAsync(db, fixture));
        else Assert.True((await CreateDayOffAsync(db, fixture)).IsDayOffRequest);
        Assert.Equal(rejects ? 1 : 2, await db.ShiftCorrectionRequests.CountAsync());
        Assert.Equal(2, await db.ScheduleSlots.CountAsync());
    }

    internal static EmployeeShiftCorrectionsController EmployeeController(DataAccessLayer.Models.DataBaseContext.AppDbContext db, Fixture fixture,
        ManagerEditLockService? locks = null)
    {
        var controller = new EmployeeShiftCorrectionsController(db, locks ?? new(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(controller, fixture.EmployeeId); return controller;
    }
    internal static ManagerShiftCorrectionsController ManagerController(DataAccessLayer.Models.DataBaseContext.AppDbContext db, Fixture fixture)
    {
        var controller = new ManagerShiftCorrectionsController(db, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetManagerUser(controller, fixture.ManagerId); return controller;
    }
    private static async Task<ShiftCorrectionRequestDto> CreateDayOffAsync(DataAccessLayer.Models.DataBaseContext.AppDbContext db, Fixture fixture)
        => Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await EmployeeController(db, fixture).Create(new() {
            ScheduleId = fixture.ScheduleId, DayOfMonth = 13, RequestedFromTime = "08:00", RequestedToTime = "16:00" }, default)).Result).Value);

    [Theory]
    [InlineData("12:00", 2026, 8, true)]
    [InlineData("12:30", 2026, 8, false)]
    [InlineData("12:00", 2026, 9, false)]
    [InlineData("12:00", 2027, 8, false)]
    public async Task Create_ChecksOtherPublishedSchedulesByCalendarDate(string otherFrom, int year, int month, bool rejects)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        await AddOtherScheduleAsync(db, fixture, otherFrom, year, month);
        var controller = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(controller, fixture.EmployeeId);
        Task<ActionResult<ShiftCorrectionRequestDto>> Create() => controller.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None);
        if (rejects)
        {
            await Assert.ThrowsAsync<ValidationException>(Create);
            Assert.False(await db.ShiftCorrectionRequests.AnyAsync());
        }
        else Assert.IsType<CreatedAtActionResult>((await Create()).Result);
    }

    [Fact]
    public async Task Approve_RechecksConflictsIntroducedAfterSubmission()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var employee = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(employee, fixture.EmployeeId);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None)).Result).Value);
        await AddOtherScheduleAsync(db, fixture, "12:00", 2026, 8);
        var manager = new ManagerShiftCorrectionsController(db, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetManagerUser(manager, fixture.ManagerId);
        await Assert.ThrowsAsync<ValidationException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id,
            new ApproveShiftCorrectionRequest(), CancellationToken.None));
        db.ChangeTracker.Clear();
        Assert.Equal(ShiftCorrectionStatus.Pending, (await db.ShiftCorrectionRequests.SingleAsync()).Status);
        Assert.Equal("12:00", (await db.ScheduleSlots.SingleAsync(slot => slot.Id == fixture.MorningSlotId)).ToTime);
    }

    [Fact]
    public async Task CreateAndApprove_SucceedDespitePostCommitFailures_AndRetryDoesNotApplyTwice()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var logs = System.Reflection.DispatchProxy.Create<WebApi.Services.IWorkflowLogService, FailingPostCommitProxy>();
        var notifier = System.Reflection.DispatchProxy.Create<IRealtimeNotifier, FailingPostCommitProxy>();
        var employee = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), logs, notifier);
        SetEmployeeUser(employee, fixture.EmployeeId);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None)).Result).Value);
        var manager = new ManagerShiftCorrectionsController(db, logs, notifier);
        SetManagerUser(manager, fixture.ManagerId);
        var result = await manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new ApproveShiftCorrectionRequest(), CancellationToken.None);
        Assert.Equal("approved", Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(result.Result).Value).Status);
        await Assert.ThrowsAsync<ValidationException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id,
            new ApproveShiftCorrectionRequest(), CancellationToken.None));
        Assert.Single(await db.ShiftCorrectionRequests.ToListAsync());
        Assert.Equal("12:30", (await db.ScheduleSlots.SingleAsync(slot => slot.Id == fixture.MorningSlotId)).ToTime);
    }

    [Theory]
    [InlineData("legacy", null)]
    [InlineData("missing", "no longer exists")]
    [InlineData("ambiguous", "cannot be uniquely identified")]
    [InlineData("hours", "changed after")]
    [InlineData("employee", "changed after")]
    [InlineData("day", "changed after")]
    [InlineData("collision", "conflicts with another shift position")]
    [InlineData("color", "color")]
    public async Task Approve_ResolvesOnlyUniqueUnchangedSnapshot(string scenario, string? error)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var employee = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(employee, fixture.EmployeeId);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None)).Result).Value);
        var correction = await db.ShiftCorrectionRequests.SingleAsync();
        correction.CreatedAtUtc = DateTimeOffset.UtcNow.AddDays(-2);
        await db.SaveChangesAsync();
        db.ChangeTracker.Clear();
        var original = await db.ScheduleSlots.SingleAsync(slot => slot.Id == fixture.MorningSlotId);
        if (scenario is "hours" or "employee" or "day")
        {
            if (scenario == "hours") original.ToTime = "11:30";
            if (scenario == "employee")
            {
                original.EmployeeId = null;
                original.Status = SlotStatus.UNFURNISHED;
            }
            if (scenario == "day") original.DayOfMonth = 11;
            // A matching alternative must never rescue an existing but modified original ID.
            db.ScheduleSlots.Add(TestDataFactory.CreateDalSlot(fixture.ScheduleId, 12, 3, fixture.EmployeeId, "08:00", "12:00"));
        }
        else
        {
            db.ScheduleSlots.Remove(original);
            await db.SaveChangesAsync();
            if (scenario != "missing")
                db.ScheduleSlots.Add(TestDataFactory.CreateDalSlot(fixture.ScheduleId, 12, 1, fixture.EmployeeId, "08:00", "12:00"));
            if (scenario == "ambiguous")
            {
                // Simulate legacy inconsistent data; the current schema forbids this duplicate.
                await db.Database.ExecuteSqlRawAsync("DROP INDEX ux_slot_unique_emp_per_time");
                db.ScheduleSlots.Add(TestDataFactory.CreateDalSlot(fixture.ScheduleId, 12, 3, fixture.EmployeeId, "08:00", "12:00"));
            }
            if (scenario == "collision")
                db.ScheduleSlots.Add(TestDataFactory.CreateDalSlot(fixture.ScheduleId, 12, 1, null, "08:00", "12:30"));
        }
        await db.SaveChangesAsync();
        db.ChangeTracker.Clear();
        var before = await db.ScheduleSlots.AsNoTracking().OrderBy(slot => slot.Id)
            .Select(slot => new { slot.Id, slot.EmployeeId, slot.DayOfMonth, slot.FromTime, slot.ToTime }).ToListAsync();
        var manager = new ManagerShiftCorrectionsController(db, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetManagerUser(manager, fixture.ManagerId);
        var approval = new ApproveShiftCorrectionRequest { HighlightColor = scenario == "color" ? "invalid" : "#DBEAFE" };
        if (error is not null)
        {
            var failure = await Assert.ThrowsAsync<ValidationException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, approval, CancellationToken.None));
            Assert.Contains(error, failure.Message, StringComparison.OrdinalIgnoreCase);
            db.ChangeTracker.Clear();
            var pending = await db.ShiftCorrectionRequests.AsNoTracking().SingleAsync();
            Assert.Equal(ShiftCorrectionStatus.Pending, pending.Status);
            Assert.Equal(fixture.MorningSlotId, pending.ScheduleSlotId);
            Assert.Null(pending.ReviewedAtUtc);
            Assert.Equal(before, await db.ScheduleSlots.AsNoTracking().OrderBy(slot => slot.Id)
                .Select(slot => new { slot.Id, slot.EmployeeId, slot.DayOfMonth, slot.FromTime, slot.ToTime }).ToListAsync());
            Assert.Null((await db.ScheduleCellStyles.AsNoTracking().SingleAsync()).BackgroundColorArgb);
            Assert.False(await db.ManagerShiftCorrectionSettings.AnyAsync());
        }
        else
        {
            await manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, approval, CancellationToken.None);
            db.ChangeTracker.Clear();
            var approved = await db.ShiftCorrectionRequests.AsNoTracking().SingleAsync();
            Assert.Equal(ShiftCorrectionStatus.Approved, approved.Status);
            Assert.NotEqual(fixture.MorningSlotId, approved.ScheduleSlotId);
            Assert.NotNull(approved.ReviewedAtUtc);
            Assert.Equal(fixture.ManagerId, approved.ReviewedByManagerId);
            Assert.Equal("12:30", (await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == approved.ScheduleSlotId)).ToTime);
            Assert.Equal("19:00", (await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == fixture.AfternoonSlotId)).ToTime);
            Assert.Equal(unchecked((int)0xFFDBEAFE), (await db.ScheduleCellStyles.AsNoTracking().SingleAsync()).BackgroundColorArgb);
        }
    }

    [Fact]
    public async Task Create_BlocksLogicalDuplicateWithStaleId_ButAllowsDifferentShifts()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var employee = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(employee, fixture.EmployeeId);
        var request = new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        };
        await employee.Create(request, CancellationToken.None);
        db.ChangeTracker.Clear();
        await db.ScheduleSlots.Where(slot => slot.Id == fixture.MorningSlotId).ExecuteDeleteAsync();
        var replacement = TestDataFactory.CreateDalSlot(fixture.ScheduleId, 12, 1, fixture.EmployeeId, "08:00", "12:00");
        var anotherDay = TestDataFactory.CreateDalSlot(fixture.ScheduleId, 13, 1, fixture.EmployeeId, "08:00", "12:00");
        db.ScheduleSlots.AddRange(replacement, anotherDay);
        await db.SaveChangesAsync();
        await Assert.ThrowsAsync<ValidationException>(() => employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = replacement.Id,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None));
        await employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.AfternoonSlotId,
            RequestedFromTime = "15:00", RequestedToTime = "19:30",
        }, CancellationToken.None);
        await employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = anotherDay.Id,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None);
        db.ChangeTracker.Clear();
        Assert.Equal(3, await db.ShiftCorrectionRequests.AsNoTracking().CountAsync());
    }

    [Fact]
    public async Task Approve_RejectsResolvedRequestsInvalidManagerAndWrongSchedule()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var employee = new EmployeeShiftCorrectionsController(db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(employee, fixture.EmployeeId);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>((await employee.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId, ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00", RequestedToTime = "12:30",
        }, CancellationToken.None)).Result).Value);
        var manager = new ManagerShiftCorrectionsController(db, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetManagerUser(manager, 0);
        await Assert.ThrowsAsync<BadHttpRequestException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), CancellationToken.None));
        db.ChangeTracker.Clear();
        SetManagerUser(manager, fixture.ManagerId);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => manager.Approve(fixture.ContainerId + 1, fixture.ScheduleId, created.Id, new(), CancellationToken.None));
        await Assert.ThrowsAsync<KeyNotFoundException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId + 1, created.Id, new(), CancellationToken.None));
        await manager.Reject(fixture.ContainerId, fixture.ScheduleId, created.Id, CancellationToken.None);
        await Assert.ThrowsAsync<ValidationException>(() => manager.Approve(fixture.ContainerId, fixture.ScheduleId, created.Id, new(), CancellationToken.None));
        db.ChangeTracker.Clear();
        Assert.Equal("12:00", (await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == fixture.MorningSlotId)).ToTime);
        Assert.Equal(ShiftCorrectionStatus.Rejected, (await db.ShiftCorrectionRequests.AsNoTracking().SingleAsync()).Status);
    }

    public class FailingPostCommitProxy : System.Reflection.DispatchProxy
    {
        protected override object? Invoke(System.Reflection.MethodInfo? targetMethod, object?[]? args)
            => throw new InvalidOperationException("Injected post-commit outage");
    }

    private static async Task AddOtherScheduleAsync(AppDbContext db, Fixture fixture, string from, int year, int month,
        int day = 12, string to = "14:00", string? shopName = null)
    {
        var original = await db.Schedules.SingleAsync(schedule => schedule.Id == fixture.ScheduleId);
        var shopId = original.ShopId;
        if (shopName is not null)
        {
            var shop = TestDataFactory.CreateDalShop(shopName);
            db.Add(shop);
            await db.SaveChangesAsync();
            shopId = shop.Id;
        }
        var other = TestDataFactory.CreateDalSchedule(fixture.ContainerId, shopId, year: year, month: month);
        other.PublicationStatus = SchedulePublicationStatus.Public;
        db.Schedules.Add(other);
        await db.SaveChangesAsync();
        db.ScheduleSlots.Add(TestDataFactory.CreateDalSlot(other.Id, day, 1, fixture.EmployeeId, from, to));
        await db.SaveChangesAsync();
    }

    [Fact]
    public async Task CreateAndApprove_SplitShiftUpdatesOnlyRequestedSlotAndMarksCell()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var lockService = new ManagerEditLockService();

        var employeeController = new EmployeeShiftCorrectionsController(
            db, lockService, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(employeeController, fixture.EmployeeId);

        var createResult = await employeeController.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId,
            ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00",
            RequestedToTime = "12:30",
        }, CancellationToken.None);
        var created = Assert.IsType<ShiftCorrectionRequestDto>(
            Assert.IsType<CreatedAtActionResult>(createResult.Result).Value);
        Assert.Equal("pending", created.Status);

        var repository = new DataAccessLayer.Repositories.ScheduleSlotRepository(db);
        var unchangedSlots = await repository.GetByScheduleAsync(fixture.ScheduleId);
        await repository.ReplaceForScheduleAsync(fixture.ScheduleId, unchangedSlots, overwrite: true);
        Assert.Equal(new[] { fixture.MorningSlotId, fixture.AfternoonSlotId },
            (await repository.GetByScheduleAsync(fixture.ScheduleId)).Select(slot => slot.Id));

        var employeeListResult = await employeeController.GetMine(CancellationToken.None);
        Assert.Equal(created.Id, Assert.Single(Assert.IsAssignableFrom<IEnumerable<ShiftCorrectionRequestDto>>(
            Assert.IsType<OkObjectResult>(employeeListResult.Result).Value)).Id);

        var managerController = new ManagerShiftCorrectionsController(
            db, new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetManagerUser(managerController, fixture.ManagerId);
        var managerListResult = await managerController.GetGraphRequests(
            fixture.ContainerId, fixture.ScheduleId, CancellationToken.None);
        Assert.Equal(created.Id, Assert.Single(Assert.IsAssignableFrom<IEnumerable<ShiftCorrectionRequestDto>>(
            Assert.IsType<OkObjectResult>(managerListResult.Result).Value)).Id);
        var approveResult = await managerController.Approve(
            fixture.ContainerId,
            fixture.ScheduleId,
            created.Id,
            new ApproveShiftCorrectionRequest { HighlightColor = "#FDE68A" },
            CancellationToken.None);

        var approved = Assert.IsType<ShiftCorrectionRequestDto>(Assert.IsType<OkObjectResult>(approveResult.Result).Value);
        Assert.Equal("approved", approved.Status);
        db.ChangeTracker.Clear();
        var morning = await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == fixture.MorningSlotId);
        var afternoon = await db.ScheduleSlots.AsNoTracking().SingleAsync(slot => slot.Id == fixture.AfternoonSlotId);
        var style = await db.ScheduleCellStyles.AsNoTracking().SingleAsync(item =>
            item.ScheduleId == fixture.ScheduleId && item.EmployeeId == fixture.EmployeeId && item.DayOfMonth == 12);
        Assert.Equal("08:00", morning.FromTime);
        Assert.Equal("12:30", morning.ToTime);
        Assert.Equal(("15:00", "19:00"), (afternoon.FromTime, afternoon.ToTime));
        Assert.Equal(unchecked((int)0xFFFDE68A), style.BackgroundColorArgb);
        Assert.Equal(-16777216, style.TextColorArgb);
        Assert.Equal("#FDE68A", (await db.ManagerShiftCorrectionSettings.AsNoTracking().SingleAsync()).HighlightColor);

        async Task<ShiftCorrectionRequestDto> ReadCell()
            => Assert.Single(Assert.IsAssignableFrom<IEnumerable<ShiftCorrectionRequestDto>>(
                Assert.IsType<OkObjectResult>((await managerController.GetGraphRequests(
                    fixture.ContainerId, fixture.ScheduleId, default)).Result).Value));
        var active = await ReadCell();
        Assert.Equal(created.Id, active.Id);
        Assert.Equal("08:00 - 12:30, 15:00 - 19:00", active.ActiveGraphCellValue);
        var graph = await db.Schedules.SingleAsync(item => item.Id == fixture.ScheduleId);
        var originalShopId = graph.ShopId;
        var movedShop = TestDataFactory.CreateDalShop("Other store");
        db.Add(movedShop);
        await db.SaveChangesAsync();
        graph.ShopId = movedShop.Id;
        await db.SaveChangesAsync();
        Assert.Null((await ReadCell()).ActiveGraphCellValue);
        graph.ShopId = originalShopId;
        await db.SaveChangesAsync();
        var versions = new ScheduleVersionCommitService(db);
        Assert.Null(await versions.CommitAsync(fixture.ScheduleId, fixture.ManagerId, "No-op", default));
        var other = await db.ScheduleSlots.SingleAsync(slot => slot.Id == fixture.AfternoonSlotId);
        other.ToTime = "18:45";
        await db.SaveChangesAsync();
        Assert.Null((await ReadCell()).ActiveGraphCellValue);
        await versions.CommitAsync(fixture.ScheduleId, fixture.ManagerId, "Edit", default);
        other.ToTime = "19:00";
        await db.SaveChangesAsync();
        await versions.CommitAsync(fixture.ScheduleId, fixture.ManagerId, "Retype", default);
        Assert.Null((await ReadCell()).ActiveGraphCellValue);
        Assert.Equal("approved", (await ReadCell()).Status);
    }

    [Fact]
    public async Task Create_OverlappingSplitShiftIsRejectedAndDoesNotCreateRequest()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await SeedAsync(db);
        var controller = new EmployeeShiftCorrectionsController(
            db, new ManagerEditLockService(), new NoopWorkflowLogService(), new NoopRealtimeNotifier());
        SetEmployeeUser(controller, fixture.EmployeeId);

        await Assert.ThrowsAsync<ValidationException>(() => controller.Create(new CreateShiftCorrectionRequest
        {
            ScheduleId = fixture.ScheduleId,
            ScheduleSlotId = fixture.MorningSlotId,
            RequestedFromTime = "08:00",
            RequestedToTime = "16:00",
        }, CancellationToken.None));

        Assert.False(await db.ShiftCorrectionRequests.AnyAsync());
    }

    internal static async Task<Fixture> SeedAsync(DataAccessLayer.Models.DataBaseContext.AppDbContext db)
    {
        var container = TestDataFactory.CreateDalContainer();
        var shop = TestDataFactory.CreateDalShop();
        var employee = TestDataFactory.CreateDalEmployee("Zoe", "Young", email: "zoe-correction@example.com");
        var now = DateTimeOffset.UtcNow;
        var manager = new ManagerAccountModel
        {
            Username = $"manager-{Guid.NewGuid():N}",
            DisplayName = "Ada Manager",
            PasswordHash = "test",
            PasswordUpdatedAtUtc = now,
            CreatedAtUtc = now,
            UpdatedAtUtc = now,
        };
        db.AddRange(container, shop, employee, manager);
        await db.SaveChangesAsync();

        var schedule = TestDataFactory.CreateDalSchedule(container.Id, shop.Id, name: "August Schedule", year: 2026, month: 8);
        schedule.PublicationStatus = SchedulePublicationStatus.Public;
        db.Schedules.Add(schedule);
        await db.SaveChangesAsync();
        db.ScheduleEmployees.Add(new ScheduleEmployeeModel
        {
            ScheduleId = schedule.Id,
            EmployeeId = employee.Id,
            DisplayOrder = 0,
            MinHoursMonth = 80,
        });
        var morning = TestDataFactory.CreateDalSlot(schedule.Id, 12, 1, employee.Id, "08:00", "12:00");
        var afternoon = TestDataFactory.CreateDalSlot(schedule.Id, 12, 2, employee.Id, "15:00", "19:00");
        db.ScheduleSlots.AddRange(morning, afternoon);
        db.ScheduleCellStyles.Add(new ScheduleCellStyleModel
        {
            ScheduleId = schedule.Id,
            EmployeeId = employee.Id,
            DayOfMonth = 12,
            TextColorArgb = -16777216,
        });
        await db.SaveChangesAsync();
        return new Fixture(container.Id, schedule.Id, employee.Id, manager.Id, morning.Id, afternoon.Id);
    }

    private static void SetEmployeeUser(ControllerBase controller, int employeeId) => SetUser(controller,
        AuthRoles.Employee, "employee_id", employeeId, $"employee-{employeeId}");

    private static void SetManagerUser(ControllerBase controller, int managerId) => SetUser(controller,
        AuthRoles.Manager, "manager_id", managerId, $"manager-{managerId}");

    private static void SetUser(ControllerBase controller, string role, string idClaim, int id, string name)
    {
        controller.ControllerContext = new ControllerContext
        {
            HttpContext = new DefaultHttpContext
            {
                User = new ClaimsPrincipal(new ClaimsIdentity([
                    new Claim(ClaimTypes.Name, name),
                    new Claim(ClaimTypes.Role, role),
                    new Claim(idClaim, id.ToString(System.Globalization.CultureInfo.InvariantCulture)),
                ], JwtAuthenticationDefaults.SchemeName, ClaimTypes.Name, ClaimTypes.Role)),
            },
        };
    }

    internal sealed record Fixture(int ContainerId, int ScheduleId, int EmployeeId, int ManagerId, int MorningSlotId, int AfternoonSlotId);
}
