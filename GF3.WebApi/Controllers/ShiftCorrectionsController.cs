using System.Globalization;
using DataAccessLayer.Administration;
using System.Security.Claims;
using System.Text.Json;
using System.Text.RegularExpressions;
using BusinessLogicLayer.Common;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using Microsoft.Data.Sqlite;
using WebApi.Auth;
using WebApi.Contracts.EmployeeSchedules;
using WebApi.Contracts.ShiftCorrections;
using WebApi.Realtime;
using WebApi.Services;
using WebApi.ShiftSwaps;

namespace WebApi.Controllers;

[ApiController]
[Route("api/employee-shift-corrections")]
[Authorize(Roles = AuthRoles.Employee)]
public sealed class EmployeeShiftCorrectionsController(
    AppDbContext db,
    IScheduleEditLockService scheduleEditLockService,
    IWorkflowLogService workflowLogService,
    IRealtimeNotifier realtimeNotifier) : ControllerBase
{
    [HttpGet]
    [ProducesResponseType(typeof(IReadOnlyList<ShiftCorrectionRequestDto>), StatusCodes.Status200OK)]
    public async Task<ActionResult<IReadOnlyList<ShiftCorrectionRequestDto>>> GetMine(CancellationToken cancellationToken)
    {
        var employeeId = GetRequiredEmployeeId();
        var requests = await ShiftCorrectionRules.BuildRequestQuery(db)
            .Where(request => request.EmployeeId == employeeId)
            .OrderBy(request => request.Status == ShiftCorrectionStatus.Pending ? 0 : 1)
            .ThenByDescending(request => request.Id)
            .Take(100)
            .ToListAsync(cancellationToken)
            .ConfigureAwait(false);

        return Ok(requests.Select(ShiftCorrectionRules.ToDto).ToList());
    }

    [HttpGet("history")]
    [ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
    public async Task<ActionResult<ShiftCorrectionHistoryDto>> GetHistory(
        [FromQuery] int? beforeId, [FromQuery] DateTimeOffset? reviewedSince, CancellationToken cancellationToken)
    {
        const int pageSize = 30;
        var employeeId = GetRequiredEmployeeId();
        var query = ShiftCorrectionRules.BuildRequestQuery(db).AsNoTracking()
            .Where(item => item.EmployeeId == employeeId);
        if (beforeId is { } cursor) query = query.Where(item => item.Id < cursor);
        if (reviewedSince is { } since)
        {
            var oldest = DateTimeOffset.UtcNow - EmployeeNotificationRetention.Duration;
            var cutoff = since > oldest ? since : oldest;
            var recent = ShiftCorrectionRules.ReviewedSince(db, cutoff).Where(item => item.EmployeeId == employeeId);
            query = query.Where(item => recent.Select(review => review.Id).Contains(item.Id));
        }

        var rows = await query.OrderByDescending(item => item.Id).Take(pageSize + 1).ToListAsync(cancellationToken);
        return Ok(new ShiftCorrectionHistoryDto(rows.Take(pageSize).Select(ShiftCorrectionRules.ToDto).ToArray(),
            rows.Count > pageSize ? rows[pageSize - 1].Id : null));
    }

    [HttpPost("{id:int}/cancel")]
    public async Task<ActionResult<ShiftCorrectionRequestDto>> Cancel(int id, CancellationToken cancellationToken)
    {
        var employeeId = GetRequiredEmployeeId();
        ShiftCorrectionRequestModel correction;
        try
        {
            await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken);
            var owned = db.ShiftCorrectionRequests.Where(item => item.Id == id && item.EmployeeId == employeeId);
            if (!await owned.AnyAsync(cancellationToken)) return NotFound();
            var now = DateTimeOffset.UtcNow;
            var affected = await owned.Where(item => item.Status == ShiftCorrectionStatus.Pending)
                .ExecuteUpdateAsync(update => update.SetProperty(item => item.Status, ShiftCorrectionStatus.Cancelled)
                    .SetProperty(item => item.CancelledAtUtc, now), cancellationToken);
            if (affected != 1) return CancelConflict();

            correction = await ShiftCorrectionRules.BuildRequestQuery(db).AsNoTracking()
                .SingleAsync(item => item.Id == id, cancellationToken);
            await transaction.CommitAsync(cancellationToken);
        }
        catch (Exception exception) when (ShiftCorrectionRules.IsReviewConflict(exception))
        {
            return CancelConflict();
        }

        var schedule = correction.Schedule;
        const string reason = "employee-shift-correction-cancelled";
        await PostCommitActions.RunAsync(HttpContext, () => workflowLogService.LogAsync(User,
            $"Cancelled shift correction #{id} in schedule \"{schedule.Name}\".", cancellationToken));
        await PostCommitActions.RunAsync(HttpContext, () => realtimeNotifier.NotifyShiftSwapsChangedAsync(
            schedule.ContainerId, schedule.Id, schedule.Id, reason, id));
        await PostCommitActions.RunAsync(HttpContext, () => realtimeNotifier.NotifyManagerDataChangedAsync(
            ManagerEditResourceTypes.Schedule, $"{schedule.ContainerId}:{schedule.Id}", reason, schedule.ContainerId, schedule.Id));
        return Ok(ShiftCorrectionRules.ToDto(correction));
    }

    private ConflictObjectResult CancelConflict() => Conflict(new ProblemDetails
    {
        Status = StatusCodes.Status409Conflict,
        Title = "Only pending shift corrections can be cancelled.",
    });

    [HttpGet("schedules")]
    [ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
    public async Task<ActionResult<IReadOnlyList<ShiftCorrectionScheduleDto>>> GetSchedules(
        [FromServices] IScheduleLastUpdateService scheduleLastUpdateService, CancellationToken cancellationToken)
    {
        var employeeId = GetRequiredEmployeeId();
        if (!await db.Employees.AnyAsync(employee => employee.Id == employeeId && !employee.IsDeleted, cancellationToken))
            return Forbid();

        var schedules = await db.Schedules.AsNoTracking()
            .Where(schedule => schedule.PublicationStatus == SchedulePublicationStatus.Public)
            .OrderByDescending(schedule => schedule.Year).ThenByDescending(schedule => schedule.Month)
            .ThenBy(schedule => schedule.Name).ThenBy(schedule => schedule.Id)
            .Select(schedule => new
            {
                schedule.Id, schedule.Name, ShopName = schedule.Shop.Name, schedule.Year, schedule.Month, schedule.PublishedAtUtc,
                Slots = schedule.Slots.Where(slot => slot.EmployeeId == employeeId)
                    .OrderBy(slot => slot.DayOfMonth).ThenBy(slot => slot.SlotNo)
                    .Select(slot => new EmployeeScheduleSlotDto
                    {
                        Id = slot.Id,
                        EmployeeId = slot.EmployeeId,
                        DayOfMonth = slot.DayOfMonth,
                        SlotNo = slot.SlotNo,
                        FromTime = slot.FromTime,
                        ToTime = slot.ToTime,
                        Status = slot.Status.ToString(),
                    }).ToList(),
            }).ToListAsync(cancellationToken);
        var updates = await scheduleLastUpdateService.GetLastUpdatesAsync(schedules.Select(schedule => schedule.Id), cancellationToken);
        var reservedSlots = await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(db,
            schedules.SelectMany(schedule => schedule.Slots).Select(slot => slot.Id), cancellationToken);

        return Ok(schedules.Select(schedule => new ShiftCorrectionScheduleDto
        {
            Id = schedule.Id,
            Name = schedule.Name,
            ShopName = schedule.ShopName,
            Year = schedule.Year,
            Month = schedule.Month,
            LastUpdatedAtUtc = updates.TryGetValue(schedule.Id, out var updated) ? updated : schedule.PublishedAtUtc,
            Slots = schedule.Slots,
            BlockedSlotReasons = schedule.Slots.Where(slot => reservedSlots.Contains(slot.Id))
                .ToDictionary(slot => slot.Id, _ => ShiftRequestConflictRules.PendingSwap),
        }).ToList());
    }

    [HttpPost]
    [ProducesResponseType(typeof(ShiftCorrectionRequestDto), StatusCodes.Status201Created)]
    public async Task<ActionResult<ShiftCorrectionRequestDto>> Create(
        [FromBody] CreateShiftCorrectionRequest request,
        CancellationToken cancellationToken)
    {
        var employeeId = GetRequiredEmployeeId();
        var removeShift = request.RequestType == "removeShift";
        if (request.RequestType is not (null or "removeShift"))
            throw ValidationException.ForField(nameof(request.RequestType), "Invalid shift correction request type.");

        ScheduleModel schedule;
        ScheduleSlotModel? slot = null;
        ShiftCorrectionRemovalSnapshot? removal = null;
        ShiftCorrectionRequestModel model;
        int day;
        var committed = false;
        try
        {
            await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
            if (!await db.Employees.AnyAsync(item => item.Id == employeeId && !item.IsDeleted, cancellationToken).ConfigureAwait(false))
                throw ValidationException.ForField(nameof(request.ScheduleId), "Published schedule was not found for your account.");
            schedule = await db.Schedules
                .Include(item => item.Container)
                .Include(item => item.Shop)
                .Include(item => item.Slots)
                .FirstOrDefaultAsync(item =>
                    item.Id == request.ScheduleId &&
                    item.PublicationStatus == SchedulePublicationStatus.Public &&
                    ((!removeShift && request.ScheduleSlotId == null) ||
                        item.Employees.Any(employee => employee.EmployeeId == employeeId)),
                    cancellationToken)
                .ConfigureAwait(false)
                ?? throw ValidationException.ForField(nameof(request.ScheduleId), "Published schedule was not found for your account.");

            if (scheduleEditLockService.IsLocked(schedule.ContainerId, schedule.Id))
            {
                return Conflict(new ProblemDetails
                {
                    Type = "edit_lock_conflict",
                    Status = StatusCodes.Status409Conflict,
                    Detail = "This schedule is being edited by a manager. Try again after the manager saves changes.",
                });
            }

            if ((request.ScheduleSlotId is null) == (request.DayOfMonth is null) || request.ScheduleSlotId is <= 0)
            {
                throw new ValidationException("Choose either an assigned shift or a day off.");
            }

            if (removeShift && (request.DayOfMonth is null || request.RequestedFromTime is not null || request.RequestedToTime is not null))
                throw ValidationException.ForField(nameof(request.DayOfMonth), "Choose a day with assigned shifts to request the day off.");

            var requestedFromTime = removeShift ? null : ShiftCorrectionRules.NormalizeTime(request.RequestedFromTime, nameof(request.RequestedFromTime));
            var requestedToTime = removeShift ? null : ShiftCorrectionRules.NormalizeTime(request.RequestedToTime, nameof(request.RequestedToTime));
            if (!removeShift) ShiftCorrectionRules.ValidatePeriod(requestedFromTime!, requestedToTime!);
            var comment = string.IsNullOrWhiteSpace(request.Comment) ? null : request.Comment.Trim();
            if (comment is { Length: > 1000 })
                throw ValidationException.ForField(nameof(request.Comment), "The comment must be at most 1000 characters.");

            if (request.ScheduleSlotId is { } slotId)
            {
                slot = schedule.Slots.SingleOrDefault(item => item.Id == slotId)
                    ?? throw ValidationException.ForField(nameof(request.ScheduleSlotId), "Shift was not found in this schedule.");
                if (slot.EmployeeId != employeeId)
                    throw ValidationException.ForField(nameof(request.ScheduleSlotId), "You can only correct your own assigned shift.");
                if (slot.FromTime == requestedFromTime && slot.ToTime == requestedToTime)
                    throw new ValidationException("Change at least one boundary before sending the request.");
                day = slot.DayOfMonth;
            }
            else
            {
                day = request.DayOfMonth!.Value;
                if (removeShift)
                {
                    if (day < 1 || day > DateTime.DaysInMonth(schedule.Year, schedule.Month))
                        throw ValidationException.ForField(nameof(request.DayOfMonth), "Choose a valid day of this month.");
                    removal = ShiftCorrectionRules.CaptureRemoval(schedule, schedule.Slots.Where(item =>
                        item.EmployeeId == employeeId && item.DayOfMonth == day));
                    if (removal.Shifts.Count == 0)
                        throw ValidationException.ForField(nameof(request.DayOfMonth), "Choose a day with assigned shifts to request the day off.");
                }
                else
                {
                    await ShiftCorrectionRules.ValidateDayOffAsync(db, schedule, employeeId, day,
                        requestedFromTime!, requestedToTime!, cancellationToken).ConfigureAwait(false);
                    if (await ShiftRequestConflictRules.HasIncomingSwapReservationAsync(db, schedule, employeeId, day,
                        new(requestedFromTime!, requestedToTime!), cancellationToken))
                        return Conflict(ShiftCorrectionRules.PendingSwapConflict());
                }
            }

            var affectedSlotIds = slot is not null ? [slot.Id] : removal?.Shifts.Select(shift => shift.SlotId) ?? [];
            if ((await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(db, affectedSlotIds, cancellationToken)).Count > 0)
                return Conflict(ShiftCorrectionRules.PendingSwapConflict());

            if (await db.ShiftCorrectionRequests.AnyAsync(item =>
                    item.ScheduleId == schedule.Id && item.EmployeeId == employeeId && item.DayOfMonth == day &&
                    item.Status == ShiftCorrectionStatus.Pending &&
                    (removeShift || item.Operation == ShiftCorrectionOperation.RemoveShift), cancellationToken).ConfigureAwait(false))
                return Conflict(new ProblemDetails { Status = 409, Title = "This day already has a pending correction request." });

            if (!removeShift)
                await ShiftCorrectionRules.ValidateEmployeeOverlapAsync(
                    db, schedule, employeeId, day, slot?.Id, requestedFromTime!, requestedToTime!, cancellationToken).ConfigureAwait(false);

            var hasPendingRequest = slot is not null && await db.ShiftCorrectionRequests
                .AnyAsync(item =>
                    (item.ScheduleSlotId == slot.Id ||
                        (item.ScheduleId == schedule.Id && item.EmployeeId == employeeId &&
                         item.DayOfMonth == day && item.OriginalFromTime == slot.FromTime &&
                         item.OriginalToTime == slot.ToTime)) &&
                    item.Status == ShiftCorrectionStatus.Pending,
                    cancellationToken)
                .ConfigureAwait(false);
            if (hasPendingRequest)
            {
                throw ValidationException.ForField(nameof(request.ScheduleSlotId), "This shift already has a pending correction request.");
            }

            model = new ShiftCorrectionRequestModel
            {
                ScheduleId = schedule.Id,
                ScheduleSlotId = slot?.Id,
                DayOfMonth = day,
                EmployeeId = employeeId,
                OriginalFromTime = slot?.FromTime,
                OriginalToTime = slot?.ToTime,
                RequestedFromTime = requestedFromTime,
                RequestedToTime = requestedToTime,
                Operation = removeShift ? ShiftCorrectionOperation.RemoveShift : ShiftCorrectionOperation.ChangeTimes,
                RemovalSnapshotJson = removal is null ? null : JsonSerializer.Serialize(removal),
                Comment = comment,
                Status = ShiftCorrectionStatus.Pending,
                CreatedAtUtc = DateTimeOffset.UtcNow,
            };
            db.ShiftCorrectionRequests.Add(model);
            try
            {
                await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
            }
            catch (DbUpdateException error) when (ShiftCorrectionRules.IsPendingDuplicate(error))
            {
                return Conflict(new ProblemDetails { Status = 409, Title = "A correction request is already pending." });
            }
            await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);
            committed = true;
        }
        catch (Exception error) when (!committed && ShiftSwapRules.IsSqliteWriterConflict(error))
        {
            db.ChangeTracker.Clear();
            return Conflict(new ProblemDetails
            {
                Type = "database_conflict",
                Status = StatusCodes.Status409Conflict,
                Detail = ShiftRequestConflictRules.ConcurrentChangeMessage,
            });
        }

        var change = removal is null
            ? $"{(slot is null ? "day off" : $"{slot.FromTime}-{slot.ToTime}")} to {model.RequestedFromTime}-{model.RequestedToTime}"
            : $"day off requested ({removal.Shifts.Count} assigned shifts)";
        await PostCommitActions.RunAsync(HttpContext, () => workflowLogService.LogAsync(
            User,
            $"Requested a shift correction in schedule \"{schedule.Name}\" for {schedule.Year}-{schedule.Month:00}-{day:00}: {change}.",
            cancellationToken)).ConfigureAwait(false);
        await PostCommitActions.RunAsync(HttpContext, () => realtimeNotifier.NotifyShiftSwapsChangedAsync(
            schedule.ContainerId,
            schedule.Id,
            schedule.Id,
            "employee-shift-correction-created",
            model.Id)).ConfigureAwait(false);

        var created = await ShiftCorrectionRules.BuildRequestQuery(db)
            .SingleAsync(item => item.Id == model.Id, cancellationToken)
            .ConfigureAwait(false);
        return CreatedAtAction(nameof(GetMine), ShiftCorrectionRules.ToDto(created));
    }

    private int GetRequiredEmployeeId()
        => int.TryParse(User.FindFirstValue("employee_id"), out var employeeId) && employeeId > 0
            ? employeeId
            : throw new BadHttpRequestException("The current employee session is invalid.");
}

[ApiController]
[Route("api/manager-shift-correction-settings")]
[Authorize(Roles = AuthRoles.Manager)]
public sealed class ManagerShiftCorrectionSettingsController(AppDbContext db) : ControllerBase
{
    [HttpGet]
    [ProducesResponseType(typeof(ShiftCorrectionSettingDto), StatusCodes.Status200OK)]
    public async Task<ActionResult<ShiftCorrectionSettingDto>> GetCurrent(CancellationToken cancellationToken)
    {
        var managerId = GetRequiredManagerId();
        var color = await db.ManagerShiftCorrectionSettings
            .AsNoTracking()
            .Where(setting => setting.ManagerAccountId == managerId)
            .Select(setting => setting.HighlightColor)
            .SingleOrDefaultAsync(cancellationToken)
            .ConfigureAwait(false);
        return Ok(new ShiftCorrectionSettingDto { HighlightColor = color ?? ShiftCorrectionRules.DefaultHighlightColor });
    }

    [HttpPut]
    [ProducesResponseType(typeof(ShiftCorrectionSettingDto), StatusCodes.Status200OK)]
    public async Task<ActionResult<ShiftCorrectionSettingDto>> Save(
        [FromBody] SaveShiftCorrectionSettingRequest request,
        CancellationToken cancellationToken)
    {
        var color = ShiftCorrectionRules.NormalizeColor(request.HighlightColor, nameof(request.HighlightColor));
        await ShiftCorrectionRules.UpsertSettingAsync(db, GetRequiredManagerId(), color, cancellationToken).ConfigureAwait(false);
        await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
        return Ok(new ShiftCorrectionSettingDto { HighlightColor = color });
    }

    private int GetRequiredManagerId()
        => int.TryParse(User.FindFirstValue("manager_id"), out var managerId) && managerId > 0
            ? managerId
            : throw new BadHttpRequestException("The current manager session is invalid.");
}

[ApiController]
[Route("api/containers/{containerId:int}/graphs/{graphId:int}/shift-corrections")]
[Authorize(Roles = AuthRoles.Manager)]
public sealed class ManagerShiftCorrectionsController(
    AppDbContext db,
    IWorkflowLogService workflowLogService,
    IRealtimeNotifier realtimeNotifier,
    IManagerEditLockService? editLockService = null,
    ScheduleVersionCommitService? versionCommitService = null) : ControllerBase
{
    [HttpGet]
    [ProducesResponseType(typeof(IReadOnlyList<ShiftCorrectionRequestDto>), StatusCodes.Status200OK)]
    public async Task<ActionResult<IReadOnlyList<ShiftCorrectionRequestDto>>> GetGraphRequests(
        int containerId,
        int graphId,
        CancellationToken cancellationToken)
    {
        var graphExists = await db.Schedules
            .AnyAsync(item => item.Id == graphId && item.ContainerId == containerId, cancellationToken)
            .ConfigureAwait(false);
        if (!graphExists)
        {
            throw new KeyNotFoundException($"Schedule with id {graphId} was not found.");
        }

        var active = await ActiveGraphCorrectionCells.ReadAsync(db, graphId, cancellationToken);
        var activeIds = active.Keys.ToArray();
        var recent = db.ShiftCorrectionRequests.Where(item => item.ScheduleId == graphId)
            .OrderBy(item => item.Status == ShiftCorrectionStatus.Pending ? 0 : 1)
            .ThenByDescending(item => item.Id).Take(100).Select(item => item.Id);
        // Keep the usual bounded history, but never drop a protected or still marked cell.
        var requests = await ShiftCorrectionRules.BuildRequestQuery(db).AsNoTracking()
            .Where(item => item.ScheduleId == graphId && item.Schedule.ContainerId == containerId &&
                (item.Status == ShiftCorrectionStatus.Pending || activeIds.Contains(item.Id) || recent.Contains(item.Id)))
            .OrderBy(item => item.Status == ShiftCorrectionStatus.Pending ? 0 : 1)
            .ThenByDescending(item => item.Id)
            .ToListAsync(cancellationToken).ConfigureAwait(false);
        var locks = (await db.ScheduleCellLocks.AsNoTracking().Where(cell => cell.ScheduleId == graphId)
            .Select(cell => new { cell.EmployeeId, cell.DayOfMonth }).ToListAsync(cancellationToken))
            .Select(cell => (cell.EmployeeId, cell.DayOfMonth)).ToHashSet();
        return Ok(requests.Select(request =>
        {
            var dto = ShiftCorrectionRules.ToDto(request);
            dto.IsCellLocked = locks.Contains((request.EmployeeId, request.DayOfMonth));
            dto.ActiveGraphCellValue = active.GetValueOrDefault(request.Id);
            return dto;
        }).ToList());
    }

    [HttpGet("{id:int}")]
    [ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
    public async Task<ActionResult<ShiftCorrectionRequestDto>> GetGraphRequest(
        int containerId, int graphId, int id, CancellationToken cancellationToken)
    {
        var correction = await ShiftCorrectionRules.BuildRequestQuery(db).AsNoTracking()
            .SingleOrDefaultAsync(item => item.Id == id && item.ScheduleId == graphId &&
                item.Schedule.ContainerId == containerId, cancellationToken);
        if (correction is null) return NotFound();
        var dto = ShiftCorrectionRules.ToDto(correction);
        dto.IsCellLocked = await IsCellLockedAsync(correction, cancellationToken);
        return Ok(dto);
    }

    [HttpPost("{id:int}/approve")]
    [ProducesResponseType(typeof(ShiftCorrectionRequestDto), StatusCodes.Status200OK)]
    public async Task<ActionResult<ShiftCorrectionRequestDto>> Approve(
        int containerId,
        int graphId,
        int id,
        [FromBody] ApproveShiftCorrectionRequest request,
        CancellationToken cancellationToken)
    {
        try
        {
            return await ReviewAsync(containerId, graphId, id, cancellationToken,
                () => ApproveCore(containerId, graphId, id, request, cancellationToken)).ConfigureAwait(false);
        }
        catch (Exception error) when (ShiftCorrectionRules.IsReviewConflict(error))
        {
            db.ChangeTracker.Clear();
            return Conflict(new ProblemDetails { Status = 409, Title = "The schedule or request changed. Refresh and try again." });
        }
    }

    private async Task<ActionResult<ShiftCorrectionRequestDto>> ApproveCore(
        int containerId, int graphId, int id, ApproveShiftCorrectionRequest request, CancellationToken cancellationToken)
    {
        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
        var correction = await ShiftCorrectionRules.BuildRequestQuery(db)
            .SingleOrDefaultAsync(item =>
                item.Id == id &&
                item.ScheduleId == graphId &&
                item.Schedule.ContainerId == containerId,
                cancellationToken)
            .ConfigureAwait(false)
            ?? throw new KeyNotFoundException($"Shift correction with id {id} was not found.");
        if (correction.Status == ShiftCorrectionStatus.Cancelled) return CancelledDuringReview();
        EnsurePending(correction);
        if (await IsCellLockedAsync(correction, cancellationToken))
            return Conflict(new ProblemDetails { Status = 409, Title = "Unlock the affected schedule cells first." });

        var beforeAssignments = await ScheduleModificationAudit.ReadAsync(db, [graphId], cancellationToken);
        var removal = ShiftCorrectionRules.ReadRemoval(correction);
        var isDayOff = removal is null && correction.OriginalFromTime is null && correction.OriginalToTime is null;
        var requestedFrom = removal is null ? ShiftCorrectionRules.NormalizeTime(correction.RequestedFromTime, nameof(correction.RequestedFromTime)) : null;
        var requestedTo = removal is null ? ShiftCorrectionRules.NormalizeTime(correction.RequestedToTime, nameof(correction.RequestedToTime)) : null;
        ScheduleSlotModel? slot = null;
        if (removal is not null)
        {
            var affectedSlots = await db.ScheduleSlots.Where(item => item.ScheduleId == graphId &&
                item.EmployeeId == correction.EmployeeId && item.DayOfMonth == correction.DayOfMonth)
                .ToListAsync(cancellationToken).ConfigureAwait(false);
            var current = ShiftCorrectionRules.CaptureRemoval(correction.Schedule, affectedSlots);
            if (current.ContainerId != removal.ContainerId || current.Year != removal.Year || current.Month != removal.Month ||
                removal.Shifts.Count == 0 || !current.Shifts.SequenceEqual(removal.Shifts) ||
                correction.Schedule.PublicationStatus != SchedulePublicationStatus.Public ||
                !await db.ScheduleEmployees.AnyAsync(item => item.ScheduleId == graphId &&
                    item.EmployeeId == correction.EmployeeId && !item.Employee.IsDeleted, cancellationToken).ConfigureAwait(false))
                return Conflict(new ProblemDetails { Status = 409, Title = "The schedule or request changed. Refresh and try again." });

            if ((await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(db,
                removal.Shifts.Select(shift => shift.SlotId), cancellationToken)).Count > 0)
                return Conflict(ShiftCorrectionRules.PendingSwapConflict());
            foreach (var assigned in affectedSlots)
            {
                assigned.EmployeeId = null;
                assigned.Employee = null;
                assigned.Status = SlotStatus.UNFURNISHED;
            }
        }
        else if (isDayOff)
        {
            if (correction.Schedule.PublicationStatus != SchedulePublicationStatus.Public ||
                !await db.Employees.AnyAsync(item => item.Id == correction.EmployeeId && !item.IsDeleted,
                    cancellationToken).ConfigureAwait(false))
                throw new ValidationException("Published schedule was not found for this employee.");

            await ShiftCorrectionRules.ValidateDayOffAsync(db, correction.Schedule, correction.EmployeeId,
                correction.DayOfMonth, requestedFrom!, requestedTo!,
                cancellationToken, correction.Id).ConfigureAwait(false);
            ShiftCorrectionRules.ValidatePeriod(requestedFrom!, requestedTo!);
            await ShiftCorrectionRules.ValidateEmployeeOverlapAsync(db, correction.Schedule, correction.EmployeeId,
                correction.DayOfMonth, null, requestedFrom!, requestedTo!,
                cancellationToken).ConfigureAwait(false);
            if (await ShiftRequestConflictRules.HasIncomingSwapReservationAsync(db, correction.Schedule,
                correction.EmployeeId, correction.DayOfMonth, new(requestedFrom!, requestedTo!), cancellationToken))
                return Conflict(ShiftCorrectionRules.PendingSwapConflict());
            await db.Entry(correction.Schedule).Collection(schedule => schedule.Employees)
                .LoadAsync(cancellationToken).ConfigureAwait(false);
            ScheduleEmployeeEnrollment.Ensure(correction.Schedule, correction.EmployeeId);
            var lastSlotNo = await db.ScheduleSlots.Where(item => item.ScheduleId == graphId &&
                    item.DayOfMonth == correction.DayOfMonth).MaxAsync(item => (int?)item.SlotNo, cancellationToken)
                .ConfigureAwait(false) ?? 0;
            slot = new ScheduleSlotModel
            {
                ScheduleId = graphId, DayOfMonth = correction.DayOfMonth, EmployeeId = correction.EmployeeId,
                FromTime = requestedFrom!, ToTime = requestedTo!,
                Status = SlotStatus.ASSIGNED, SlotNo = lastSlotNo + 1,
            };
            db.ScheduleSlots.Add(slot);
            await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
        }
        else
        {
            if (correction.Schedule.PublicationStatus != SchedulePublicationStatus.Public ||
                !await db.ScheduleEmployees.AnyAsync(item => item.ScheduleId == graphId &&
                    item.EmployeeId == correction.EmployeeId && !item.Employee.IsDeleted, cancellationToken).ConfigureAwait(false))
                throw new ValidationException("Published schedule was not found for this employee.");
            var originalSlot = await db.ScheduleSlots
                .SingleOrDefaultAsync(item => item.Id == correction.ScheduleSlotId && item.ScheduleId == graphId, cancellationToken)
                .ConfigureAwait(false);
            if (originalSlot is null)
            {
                var candidates = await db.ScheduleSlots
                    .Where(item => item.ScheduleId == correction.ScheduleId &&
                        item.EmployeeId == correction.EmployeeId && item.DayOfMonth == correction.DayOfMonth &&
                        item.FromTime == correction.OriginalFromTime && item.ToTime == correction.OriginalToTime)
                    .Take(2).ToListAsync(cancellationToken).ConfigureAwait(false);
                if (candidates.Count == 0)
                {
                    throw new ValidationException("The original shift no longer exists. Reject this request and ask the employee to submit a new one.");
                }
                if (candidates.Count > 1)
                {
                    throw new ValidationException("The original shift cannot be uniquely identified. Reject this request and ask the employee to submit a new one.");
                }
                originalSlot = candidates[0];
            }
            slot = originalSlot;
            if (slot.EmployeeId != correction.EmployeeId ||
                slot.DayOfMonth != correction.DayOfMonth ||
                slot.FromTime != correction.OriginalFromTime ||
                slot.ToTime != correction.OriginalToTime)
            {
                throw new ValidationException("The original shift changed after this request was sent. Reject it and ask the employee to submit a new one.");
            }
            if ((await ShiftRequestConflictRules.ReadReservedSlotIdsAsync(db, [slot.Id], cancellationToken)).Count > 0)
                return Conflict(ShiftCorrectionRules.PendingSwapConflict());

            var otherSlots = await db.ScheduleSlots
                .Where(item => item.ScheduleId == graphId)
                .ToListAsync(cancellationToken)
                .ConfigureAwait(false);
            await ShiftCorrectionRules.ValidateEmployeeOverlapAsync(
                db, correction.Schedule, correction.EmployeeId, correction.DayOfMonth, slot.Id, requestedFrom!,
                requestedTo!, cancellationToken).ConfigureAwait(false);
            var collidesWithSlotNumber = otherSlots.Any(item =>
                item.Id != slot.Id &&
                item.DayOfMonth == slot.DayOfMonth &&
                item.SlotNo == slot.SlotNo &&
                item.FromTime == correction.RequestedFromTime &&
                item.ToTime == correction.RequestedToTime);
            if (collidesWithSlotNumber)
            {
                throw new ValidationException("The requested time conflicts with another shift position in this schedule.");
            }
        }

        var managerId = GetRequiredManagerId();
        var highlightColor = string.IsNullOrWhiteSpace(request.HighlightColor)
            ? await ShiftCorrectionRules.GetSettingColorAsync(db, managerId, cancellationToken).ConfigureAwait(false)
            : ShiftCorrectionRules.NormalizeColor(request.HighlightColor, nameof(request.HighlightColor));

        if (slot is not null)
        {
            correction.ScheduleSlotId = slot.Id;
            slot.FromTime = requestedFrom!;
            slot.ToTime = requestedTo!;
        }

        var style = await db.ScheduleCellStyles.SingleOrDefaultAsync(item =>
            item.ScheduleId == graphId &&
            item.EmployeeId == correction.EmployeeId &&
            item.DayOfMonth == correction.DayOfMonth,
            cancellationToken).ConfigureAwait(false);
        if (style is null)
        {
            style = new ScheduleCellStyleModel
            {
                ScheduleId = graphId,
                EmployeeId = correction.EmployeeId,
                DayOfMonth = correction.DayOfMonth,
            };
            db.ScheduleCellStyles.Add(style);
        }
        style.BackgroundColorArgb = ShiftCorrectionRules.ToArgb(highlightColor);

        correction.Status = ShiftCorrectionStatus.Approved;
        correction.ReviewedAtUtc = DateTimeOffset.UtcNow;
        correction.ReviewedByManagerId = managerId;
        await ShiftCorrectionRules.UpsertSettingAsync(db, managerId, highlightColor, cancellationToken).ConfigureAwait(false);
        await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
        var managerName = User.FindFirstValue("display_name") ?? User.Identity?.Name ?? "Manager";
        await (versionCommitService ?? new ScheduleVersionCommitService(db))
            .CommitAsync(graphId, managerId, managerName, cancellationToken, approvedCorrectionId: correction.Id).ConfigureAwait(false);
        await ScheduleModificationAudit.RecordAsync(db, [graphId], beforeAssignments, true, AuthRoles.Manager, cancellationToken, $"correction:{id}");
        await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);

        var change = removal is null
            ? $"{correction.OriginalFromTime}-{correction.OriginalToTime} to {requestedFrom}-{requestedTo}"
            : $"day off ({removal.Shifts.Count} assigned shifts removed)";
        await PostCommitActions.RunAsync(HttpContext, () => workflowLogService.LogAsync(
            User,
            $"Approved {correction.Employee.FirstName} {correction.Employee.LastName}'s shift correction in schedule \"{correction.Schedule.Name}\" for {correction.Schedule.Year}-{correction.Schedule.Month:00}-{correction.DayOfMonth:00}: {change}.",
            cancellationToken)).ConfigureAwait(false);
        await NotifyChangedAsync(correction, "manager-shift-correction-approved", scheduleChanged: true).ConfigureAwait(false);

        db.ChangeTracker.Clear();
        var approved = await ShiftCorrectionRules.BuildRequestQuery(db)
            .SingleAsync(item => item.Id == id, cancellationToken)
            .ConfigureAwait(false);
        return Ok(ShiftCorrectionRules.ToDto(approved));
    }

    [HttpPost("{id:int}/reject")]
    [ProducesResponseType(typeof(ShiftCorrectionRequestDto), StatusCodes.Status200OK)]
    public async Task<ActionResult<ShiftCorrectionRequestDto>> Reject(
        int containerId,
        int graphId,
        int id,
        CancellationToken cancellationToken)
    {
        try
        {
            return await ReviewAsync(containerId, graphId, id, cancellationToken,
                () => RejectCore(containerId, graphId, id, cancellationToken)).ConfigureAwait(false);
        }
        catch (Exception error) when (ShiftCorrectionRules.IsReviewConflict(error))
        {
            db.ChangeTracker.Clear();
            return Conflict(new ProblemDetails { Status = 409, Title = "The request changed. Refresh and try again." });
        }
    }

    private async Task<ActionResult<ShiftCorrectionRequestDto>> RejectCore(
        int containerId, int graphId, int id, CancellationToken cancellationToken)
    {
        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
        var correction = await ShiftCorrectionRules.BuildRequestQuery(db)
            .SingleOrDefaultAsync(item =>
                item.Id == id &&
                item.ScheduleId == graphId &&
                item.Schedule.ContainerId == containerId,
                cancellationToken)
            .ConfigureAwait(false)
            ?? throw new KeyNotFoundException($"Shift correction with id {id} was not found.");
        if (correction.Status == ShiftCorrectionStatus.Cancelled) return CancelledDuringReview();
        EnsurePending(correction);
        if (await IsCellLockedAsync(correction, cancellationToken))
            return Conflict(new ProblemDetails { Status = 409, Title = "Unlock the affected schedule cells first." });
        correction.Status = ShiftCorrectionStatus.Rejected;
        correction.ReviewedAtUtc = DateTimeOffset.UtcNow;
        correction.ReviewedByManagerId = GetRequiredManagerId();
        await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
        await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);

        await PostCommitActions.RunAsync(HttpContext, () => workflowLogService.LogAsync(
            User,
            $"Rejected {correction.Employee.FirstName} {correction.Employee.LastName}'s shift correction in schedule \"{correction.Schedule.Name}\" for {correction.Schedule.Year}-{correction.Schedule.Month:00}-{correction.DayOfMonth:00}.",
            cancellationToken)).ConfigureAwait(false);
        await NotifyChangedAsync(correction, "manager-shift-correction-rejected", scheduleChanged: false).ConfigureAwait(false);

        db.ChangeTracker.Clear();
        var rejected = await ShiftCorrectionRules.BuildRequestQuery(db)
            .SingleAsync(item => item.Id == id, cancellationToken)
            .ConfigureAwait(false);
        return Ok(ShiftCorrectionRules.ToDto(rejected));
    }

    private Task<bool> IsCellLockedAsync(ShiftCorrectionRequestModel correction, CancellationToken ct)
        => db.ScheduleCellLocks.AnyAsync(cell => cell.ScheduleId == correction.ScheduleId &&
            cell.EmployeeId == correction.EmployeeId && cell.DayOfMonth == correction.DayOfMonth, ct);

    private static void EnsurePending(ShiftCorrectionRequestModel correction)
    {
        if (correction.Status != ShiftCorrectionStatus.Pending)
        {
            throw new ValidationException("Only pending shift corrections can be reviewed.");
        }
    }

    private ConflictObjectResult CancelledDuringReview() => Conflict(new ProblemDetails
    {
        Type = "correction_cancelled",
        Status = StatusCodes.Status409Conflict,
        Detail = "This correction request was cancelled.",
    });

    private async Task<ActionResult<ShiftCorrectionRequestDto>> ReviewAsync(
        int containerId, int graphId, int id, CancellationToken ct,
        Func<Task<ActionResult<ShiftCorrectionRequestDto>>> review)
    {
        if (editLockService is null)
        {
            return await review().ConfigureAwait(false);
        }

        if (!await db.ShiftCorrectionRequests.AnyAsync(item => item.Id == id && item.ScheduleId == graphId
            && item.Schedule.ContainerId == containerId, ct).ConfigureAwait(false))
        {
            throw new KeyNotFoundException($"Shift correction with id {id} was not found.");
        }

        return await ManagerEditLockHttp.WithReviewLocksAsync(this, editLockService, realtimeNotifier,
            GetRequiredManagerId(), [ManagerEditLockTargets.Schedule(containerId, graphId)], review).ConfigureAwait(false);
    }

    private int GetRequiredManagerId()
        => int.TryParse(User.FindFirstValue("manager_id"), out var managerId) && managerId > 0
            ? managerId
            : throw new BadHttpRequestException("The current manager session is invalid.");

    private async Task NotifyChangedAsync(ShiftCorrectionRequestModel correction, string reason, bool scheduleChanged)
    {
        if (scheduleChanged)
        {
            await PostCommitActions.RunAsync(HttpContext, () => realtimeNotifier.NotifyScheduleChangedAsync(correction.Schedule.ContainerId, correction.ScheduleId, reason)).ConfigureAwait(false);
        }
        await PostCommitActions.RunAsync(HttpContext, () => realtimeNotifier.NotifyManagerDataChangedAsync(
            ManagerEditResourceTypes.Schedule,
            $"{correction.Schedule.ContainerId}:{correction.ScheduleId}",
            reason,
            correction.Schedule.ContainerId,
            correction.ScheduleId)).ConfigureAwait(false);
        await PostCommitActions.RunAsync(HttpContext, () => realtimeNotifier.NotifyShiftSwapsChangedAsync(
            correction.Schedule.ContainerId,
            correction.ScheduleId,
            correction.ScheduleId,
            reason,
            correction.Id)).ConfigureAwait(false);
    }
}

internal sealed record ShiftCorrectionRemovalSnapshot(int ContainerId, int Year, int Month, IReadOnlyList<ShiftCorrectionOriginalShiftDto> Shifts);

internal static class ShiftCorrectionRules
{
    internal static ProblemDetails PendingSwapConflict() => new()
    {
        Type = ShiftRequestConflictRules.PendingSwap,
        Status = StatusCodes.Status409Conflict,
        Detail = ShiftRequestConflictRules.PendingSwapMessage,
        Extensions = { ["code"] = ShiftRequestConflictRules.PendingSwap },
    };

    internal static IQueryable<ShiftCorrectionRequestModel> ReviewedSince(AppDbContext db, DateTimeOffset cutoff)
        => db.ShiftCorrectionRequests.FromSqlInterpolated($"""
            SELECT * FROM shift_correction_request
            WHERE status IN ('Approved', 'Rejected') AND julianday(reviewed_at_utc) >= julianday({cutoff})
            """);

    internal const string DefaultHighlightColor = "#FDE68A";

    internal static IQueryable<ShiftCorrectionRequestModel> BuildRequestQuery(AppDbContext db)
        => db.ShiftCorrectionRequests
            .Include(request => request.Schedule)
                .ThenInclude(schedule => schedule.Container)
            .Include(request => request.Schedule)
                .ThenInclude(schedule => schedule.Shop)
            .Include(request => request.Employee)
            .Include(request => request.ReviewedByManager);

    internal static ShiftCorrectionRemovalSnapshot CaptureRemoval(ScheduleModel schedule, IEnumerable<ScheduleSlotModel> slots)
        => new(schedule.ContainerId, schedule.Year, schedule.Month, slots.OrderBy(slot => slot.Id)
            .Select(slot => new ShiftCorrectionOriginalShiftDto(slot.Id, slot.FromTime, slot.ToTime)).ToList());

    internal static ShiftCorrectionRemovalSnapshot? ReadRemoval(ShiftCorrectionRequestModel model)
        => model.Operation == ShiftCorrectionOperation.RemoveShift
            ? JsonSerializer.Deserialize<ShiftCorrectionRemovalSnapshot>(model.RemovalSnapshotJson!)
                ?? throw new InvalidOperationException("Missing shift removal snapshot.")
            : null;

    internal static ShiftCorrectionRemovalSnapshot? TryReadRemovalSnapshot(string? json)
    {
        if (json is null) return null;
        try { return JsonSerializer.Deserialize<ShiftCorrectionRemovalSnapshot>(json); }
        catch (JsonException) { return null; }
    }

    internal static ShiftCorrectionRequestDto ToDto(ShiftCorrectionRequestModel model)
    {
        var removal = ReadRemoval(model);
        var isDayOffRequest = removal is null && model.OriginalFromTime is null && model.OriginalToTime is null;
        return new()
        {
            Id = model.Id,
            ContainerId = model.Schedule.ContainerId,
            ScheduleId = model.ScheduleId,
            ScheduleSlotId = model.ScheduleSlotId,
            IsDayOffRequest = isDayOffRequest,
            RequestType = removal is not null ? "removeShift" : isDayOffRequest ? "addShift" : "adjustShift",
            OriginalShifts = removal?.Shifts ?? [],
            ScheduleName = model.Schedule.Name,
            ShopName = model.Schedule.Shop?.Name ?? string.Empty,
            Year = removal?.Year ?? model.Schedule.Year,
            Month = removal?.Month ?? model.Schedule.Month,
            DayOfMonth = model.DayOfMonth,
            EmployeeId = model.EmployeeId,
            EmployeeName = $"{model.Employee.FirstName} {model.Employee.LastName}".Trim(),
            OriginalFromTime = model.OriginalFromTime,
            OriginalToTime = model.OriginalToTime,
            RequestedFromTime = model.RequestedFromTime,
            RequestedToTime = model.RequestedToTime,
            Comment = model.Comment,
            Status = model.Status.ToString().ToLowerInvariant(),
            CreatedAtUtc = model.CreatedAtUtc,
            ReviewedAtUtc = model.ReviewedAtUtc,
            CancelledAtUtc = model.CancelledAtUtc,
            ReviewedByManagerName = model.ReviewedByManager?.DisplayName,
        };
    }

    internal static string NormalizeTime(string? value, string fieldName)
    {
        var formats = new[] { "H:mm", "HH:mm" };
        if (!TimeOnly.TryParseExact(value?.Trim(), formats, CultureInfo.InvariantCulture, DateTimeStyles.None, out var time))
        {
            throw ValidationException.ForField(fieldName, "Enter time in HH:mm format.");
        }
        return time.ToString("HH:mm", CultureInfo.InvariantCulture);
    }

    internal static void ValidatePeriod(string fromTime, string toTime)
    {
        if (string.CompareOrdinal(fromTime, toTime) >= 0)
        {
            throw new ValidationException("Shift start must be earlier than shift end.");
        }
    }

    internal static async Task ValidateEmployeeOverlapAsync(
        AppDbContext db,
        ScheduleModel schedule,
        int employeeId,
        int dayOfMonth,
        int? excludedSlotId,
        string fromTime,
        string toTime,
        CancellationToken cancellationToken)
    {
        var slots = await db.ScheduleSlots.AsNoTracking()
            .Where(slot => (excludedSlotId == null || slot.Id != excludedSlotId) &&
                slot.EmployeeId == employeeId &&
                slot.DayOfMonth == dayOfMonth &&
                slot.Schedule.Year == schedule.Year && slot.Schedule.Month == schedule.Month &&
                (slot.ScheduleId == schedule.Id || slot.Schedule.PublicationStatus == SchedulePublicationStatus.Public))
            .ToListAsync(cancellationToken).ConfigureAwait(false);
        var overlaps = slots.Any(slot =>
            string.CompareOrdinal(slot.FromTime, toTime) < 0 &&
            string.CompareOrdinal(fromTime, slot.ToTime) < 0);
        if (overlaps)
        {
            throw new ValidationException("The corrected shift cannot overlap another period on the same day.");
        }
    }

    internal static async Task ValidateDayOffAsync(AppDbContext db, ScheduleModel schedule, int employeeId,
        int day, string fromTime, string toTime, CancellationToken cancellationToken, int? excludedRequestId = null)
    {
        if (day < 1 || day > DateTime.DaysInMonth(schedule.Year, schedule.Month))
            throw ValidationException.ForField("DayOfMonth", "Choose a valid day of this month.");

        if (await db.ScheduleSlots.AnyAsync(slot => slot.ScheduleId == schedule.Id &&
                slot.EmployeeId == employeeId && slot.DayOfMonth == day, cancellationToken).ConfigureAwait(false))
            throw new ValidationException("This date is not a day off. You already have an assigned shift.");

        var pending = await db.ShiftCorrectionRequests.AsNoTracking().Where(item => item.EmployeeId == employeeId &&
                item.DayOfMonth == day && item.Status == ShiftCorrectionStatus.Pending &&
                (excludedRequestId == null || item.Id != excludedRequestId) &&
                item.Schedule.Year == schedule.Year && item.Schedule.Month == schedule.Month &&
                (item.ScheduleId == schedule.Id || item.Schedule.PublicationStatus == SchedulePublicationStatus.Public))
            .ToListAsync(cancellationToken).ConfigureAwait(false);
        if (pending.Any(item =>
                (item.ScheduleId == schedule.Id && item.OriginalFromTime is null) ||
                (string.CompareOrdinal(item.RequestedFromTime, toTime) < 0 &&
                 string.CompareOrdinal(fromTime, item.RequestedToTime) < 0)))
            throw new ValidationException("This day already has a pending correction request.");
    }

    internal static bool IsPendingDuplicate(DbUpdateException error)
        => error.InnerException is SqliteException { SqliteExtendedErrorCode: 2067 } sqlite &&
           sqlite.Message.Contains("shift_correction_request.", StringComparison.Ordinal);

    internal static bool IsReviewConflict(Exception error)
        => error is DbUpdateConcurrencyException ||
           error is SqliteException { SqliteErrorCode: 5 or 6 } ||
           error is DbUpdateException { InnerException: SqliteException { SqliteErrorCode: 5 or 6 } } ||
           error is DbUpdateException { InnerException: SqliteException { SqliteExtendedErrorCode: 2067 } sqlite } &&
           (sqlite.Message.Contains("schedule_slot.", StringComparison.Ordinal) ||
            sqlite.Message.Contains("schedule_employee.", StringComparison.Ordinal) ||
            sqlite.Message.Contains("schedule_cell_style.", StringComparison.Ordinal) ||
            sqlite.Message.Contains("manager_shift_correction_setting.", StringComparison.Ordinal) ||
            sqlite.Message.Contains("schedule_version.", StringComparison.Ordinal) ||
            sqlite.Message.Contains("shift_correction_request.", StringComparison.Ordinal));

    internal static string NormalizeColor(string? value, string fieldName)
    {
        var normalized = value?.Trim().ToUpperInvariant() ?? string.Empty;
        if (!Regex.IsMatch(normalized, "^#[0-9A-F]{6}$", RegexOptions.CultureInvariant))
        {
            throw ValidationException.ForField(fieldName, "Choose a valid six-digit highlight color.");
        }
        return normalized;
    }

    internal static int ToArgb(string color)
    {
        var rgb = uint.Parse(color.AsSpan(1), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
        return unchecked((int)(0xFF000000u | rgb));
    }

    internal static async Task<string> GetSettingColorAsync(
        AppDbContext db,
        int managerId,
        CancellationToken cancellationToken)
        => await db.ManagerShiftCorrectionSettings
            .Where(setting => setting.ManagerAccountId == managerId)
            .Select(setting => setting.HighlightColor)
            .SingleOrDefaultAsync(cancellationToken)
            .ConfigureAwait(false) ?? DefaultHighlightColor;

    internal static async Task UpsertSettingAsync(
        AppDbContext db,
        int managerId,
        string color,
        CancellationToken cancellationToken)
    {
        var setting = await db.ManagerShiftCorrectionSettings
            .SingleOrDefaultAsync(item => item.ManagerAccountId == managerId, cancellationToken)
            .ConfigureAwait(false);
        if (setting is null)
        {
            db.ManagerShiftCorrectionSettings.Add(new ManagerShiftCorrectionSettingModel
            {
                ManagerAccountId = managerId,
                HighlightColor = color,
            });
            return;
        }
        setting.HighlightColor = color;
    }
}
