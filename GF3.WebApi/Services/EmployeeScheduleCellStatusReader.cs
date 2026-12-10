using System.Text.Json;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.EmployeeSchedules;
using WebApi.Contracts.ShiftSwaps;
using WebApi.Controllers;
using WebApi.ShiftSwaps;
using static WebApi.ShiftSwaps.ShiftSwapRules;

namespace WebApi.Services;

internal static class EmployeeScheduleCellStatusReader
{
    private static readonly string[] Kinds = ["correctionPending", "swapPending", "correctionApproved", "swapCompleted"];

    internal static async Task<Dictionary<int, IReadOnlyList<EmployeeScheduleCellStatusDto>>> ReadAsync(
        AppDbContext db, int[] graphIds, CancellationToken ct)
    {
        if (graphIds.Length == 0) return [];
        var periods = await db.Schedules.AsNoTracking().Where(graph => graphIds.Contains(graph.Id))
            .Select(graph => new { graph.Id, graph.Year, graph.Month }).ToDictionaryAsync(graph => graph.Id, ct);
        var cells = new Dictionary<(int Graph, int Day, int Row), (string Label, HashSet<string> Kinds)>();

        void Add(int graphId, int year, int month, int day, int? row, string? label, string kind)
        {
            if (row is null or 0 || !periods.TryGetValue(graphId, out var period) || period.Year != year ||
                period.Month != month || day < 1 || day > DateTime.DaysInMonth(year, month)) return;
            var key = (graphId, day, row.Value);
            if (!cells.TryGetValue(key, out var cell))
            {
                cell = (label?.Trim() ?? "", []);
                cells.Add(key, cell);
            }
            cell.Kinds.Add(kind);
        }

        var corrections = await db.ShiftCorrectionRequests.AsNoTracking().Where(row =>
                graphIds.Contains(row.ScheduleId) && (row.Status == ShiftCorrectionStatus.Pending || row.Status == ShiftCorrectionStatus.Approved))
            .Select(row => new { row.ScheduleId, row.Schedule.Year, row.Schedule.Month, row.DayOfMonth,
                row.EmployeeId, row.Employee.FirstName, row.Employee.LastName, row.Status, row.RemovalSnapshotJson })
            .ToListAsync(ct);
        foreach (var row in corrections)
        {
            var removal = ShiftCorrectionRules.TryReadRemovalSnapshot(row.RemovalSnapshotJson);
            Add(row.ScheduleId, removal?.Year ?? row.Year, removal?.Month ?? row.Month, row.DayOfMonth, row.EmployeeId,
                $"{row.FirstName} {row.LastName}", row.Status == ShiftCorrectionStatus.Pending ? Kinds[0] : Kinds[2]);
        }

        var history = db.ShiftSwapHistories.AsNoTracking();
        var accepted = await history.Where(row => graphIds.Contains(row.ScheduleId))
            .Concat(history.Where(row => row.RequestKind == ShiftSwapRequestKind.Exchange &&
                row.ReturnScheduleId.HasValue && graphIds.Contains(row.ReturnScheduleId.Value) && !graphIds.Contains(row.ScheduleId)))
            .Select(row => new { row.SourceShiftSwapRequestId, row.ScheduleId, row.Year, row.Month, row.DayOfMonth,
                row.FromEmployeeId, row.FromEmployeeName, row.IsManagerCreated, row.ManualColumnId, row.ManualColumnName,
                row.AcceptedByEmployeeId, row.AcceptedByEmployeeName, row.RequestKind, row.ReturnScheduleId,
                row.ReturnYear, row.ReturnMonth, row.ReturnDayOfMonth }).ToListAsync(ct);
        var acceptedIds = accepted.Select(row => row.SourceShiftSwapRequestId).ToHashSet();
        foreach (var row in accepted)
        {
            var owner = row.FromEmployeeId ?? ManualRowId(row.IsManagerCreated, row.ManualColumnId);
            if (owner.HasValue && row.AcceptedByEmployeeId > 0)
            {
                Add(row.ScheduleId, row.Year, row.Month, row.DayOfMonth, owner, row.ManualColumnName ?? row.FromEmployeeName, Kinds[3]);
                Add(row.ScheduleId, row.Year, row.Month, row.DayOfMonth, row.AcceptedByEmployeeId, row.AcceptedByEmployeeName, Kinds[3]);
            }
            if (row.RequestKind == ShiftSwapRequestKind.Exchange && row.ReturnScheduleId is { } returnId &&
                row.ReturnYear is { } returnYear && row.ReturnMonth is { } returnMonth && row.ReturnDayOfMonth is { } returnDay &&
                row.FromEmployeeId is > 0 && row.AcceptedByEmployeeId > 0)
            {
                Add(returnId, returnYear, returnMonth, returnDay, row.AcceptedByEmployeeId, row.AcceptedByEmployeeName, Kinds[3]);
                Add(returnId, returnYear, returnMonth, returnDay, row.FromEmployeeId, row.FromEmployeeName, Kinds[3]);
            }
        }

        var swaps = db.ShiftSwapRequests.AsNoTracking()
            .Where(swap => swap.Status == ShiftSwapStatus.Open || swap.Status == ShiftSwapStatus.Accepted);
        var relevant = await swaps.Where(swap => graphIds.Contains(swap.ScheduleId))
            .Concat(swaps.Where(swap => swap.ReturnScheduleId.HasValue && graphIds.Contains(swap.ReturnScheduleId.Value) &&
                !graphIds.Contains(swap.ScheduleId)))
            .Include(swap => swap.Schedule).Include(swap => swap.ScheduleSlot)
            .Include(swap => swap.FromEmployee).Include(swap => swap.TargetEmployee).Include(swap => swap.AcceptedByEmployee)
            .ToListAsync(ct);
        var returnSlotIds = relevant.Where(swap => swap.ReturnScheduleSlotId.HasValue)
            .Select(swap => swap.ReturnScheduleSlotId!.Value).Distinct().ToArray();
        var returnSlots = await db.ScheduleSlots.AsNoTracking().Include(slot => slot.Schedule)
            .Where(slot => returnSlotIds.Contains(slot.Id)).ToDictionaryAsync(slot => slot.Id, ct);
        var now = DateTimeOffset.UtcNow;

        foreach (var swap in relevant)
        {
            if (acceptedIds.Contains(swap.Id)) continue;
            var ownerId = swap.FromEmployeeId ?? ManualRowId(swap.IsManagerCreated, swap.ManualColumnId);
            var ownerName = swap.IsManagerCreated ? GraphManualColumnLabelResolver.Resolve(swap.Schedule.Note, swap.ManualColumnId)
                : GetEmployeeName(swap.FromEmployee, swap.FromEmployeeId);
            var returned = returnSlots.GetValueOrDefault(swap.ReturnScheduleSlotId ?? 0);
            if (swap.Status == ShiftSwapStatus.Open)
            {
                if (!IsLiveOpenSwap(swap, returned, now)) continue;
                var day = swap.ScheduleSlot!.DayOfMonth;
                Add(swap.ScheduleId, swap.Schedule.Year, swap.Schedule.Month, day, ownerId, ownerName, Kinds[1]);
                if (returned is not null && swap.RequestKind == ShiftSwapRequestKind.Exchange)
                    Add(returned.ScheduleId, returned.Schedule.Year, returned.Schedule.Month, returned.DayOfMonth,
                        swap.TargetEmployeeId, GetEmployeeName(swap.TargetEmployee, swap.TargetEmployeeId), Kinds[1]);
                continue;
            }

            var acceptedName = GetEmployeeName(swap.AcceptedByEmployee, swap.AcceptedByEmployeeId);
            var archived = TryReadArchive(swap);
            var acceptedId = swap.AcceptedByEmployeeId ?? archived?.AcceptedByEmployeeId;
            ownerId ??= archived?.FromEmployeeId ?? ManualRowId(archived?.IsManagerCreated == true, archived?.ManualColumnId);
            if (ownerId is null || acceptedId is not > 0) continue;
            var sourceDay = archived?.DayOfMonth ?? swap.ScheduleSlot?.DayOfMonth;
            if (sourceDay is { } completedDay)
            {
                var year = archived?.Year ?? swap.Schedule.Year;
                var month = archived?.Month ?? swap.Schedule.Month;
                Add(swap.ScheduleId, year, month, completedDay, ownerId, archived?.FromEmployeeName ?? ownerName, Kinds[3]);
                Add(swap.ScheduleId, year, month, completedDay, acceptedId, archived?.AcceptedByEmployeeName ?? acceptedName, Kinds[3]);
            }
            if (swap.RequestKind == ShiftSwapRequestKind.Exchange &&
                (archived?.ReturnScheduleId ?? swap.ReturnScheduleId) is { } backId &&
                (archived?.ReturnYear ?? returned?.Schedule.Year) is { } backYear &&
                (archived?.ReturnMonth ?? returned?.Schedule.Month) is { } backMonth &&
                (archived?.ReturnDayOfMonth ?? returned?.DayOfMonth) is { } backDay)
            {
                Add(backId, backYear, backMonth, backDay, ownerId, archived?.FromEmployeeName ?? ownerName, Kinds[3]);
                Add(backId, backYear, backMonth, backDay, acceptedId, archived?.AcceptedByEmployeeName ?? acceptedName, Kinds[3]);
            }
        }

        return cells.GroupBy(entry => entry.Key.Graph).ToDictionary(group => group.Key,
            group => (IReadOnlyList<EmployeeScheduleCellStatusDto>)group.OrderBy(entry => entry.Key.Day).ThenBy(entry => entry.Key.Row)
                .Select(entry => new EmployeeScheduleCellStatusDto(entry.Key.Day, entry.Key.Row, entry.Value.Label,
                    Kinds.Where(entry.Value.Kinds.Contains).ToArray())).ToArray());
    }

    private static int? ManualRowId(bool manual, int? columnId) => manual && columnId is > 0 ? -columnId : null;

    private static ShiftSwapDto? TryReadArchive(ShiftSwapRequestModel swap)
    {
        if (!ShiftSwapArchive.IsArchived(swap)) return null;
        try { return ShiftSwapArchive.ReadView(swap.ArchivedViewsJson!, 0); }
        catch (Exception exception) when (exception is JsonException or KeyNotFoundException or InvalidOperationException) { return null; }
    }

    private static bool IsLiveOpenSwap(ShiftSwapRequestModel swap, ScheduleSlotModel? returned, DateTimeOffset now)
    {
        if (swap.ScheduleSlot is not { } slot || slot.ScheduleId != swap.ScheduleId ||
            swap.Schedule.PublicationStatus != SchedulePublicationStatus.Public || !swap.Schedule.AllowSwap ||
            !ContainsPeriod(slot, swap.OfferedFromTime, swap.OfferedToTime)) return false;
        if (swap.IsManagerCreated)
            return swap.ManualColumnId is > 0 && slot.EmployeeId is null && IsBeforeManualOfferEnd(swap.Schedule.Year,
                swap.Schedule.Month, slot.DayOfMonth, swap.OfferedToTime ?? slot.ToTime, now);
        if (swap.FromEmployeeId is not > 0 || slot.EmployeeId != swap.FromEmployeeId || slot.Status != SlotStatus.ASSIGNED)
            return false;
        if (swap.RequestKind != ShiftSwapRequestKind.Exchange) return true;
        if (returned is null || returned.ScheduleId != swap.ReturnScheduleId || swap.TargetEmployeeId is not > 0 ||
            returned.EmployeeId != swap.TargetEmployeeId || returned.Status != SlotStatus.ASSIGNED ||
            returned.Schedule.PublicationStatus != SchedulePublicationStatus.Public || !returned.Schedule.AllowSwap ||
            !ContainsPeriod(returned, swap.ReturnFromTime, swap.ReturnToTime)) return false;
        if (swap.ArchivedViewsJson is null) return true;
        return ShiftSwapArchive.ReadReservation(swap) is { } reservation &&
            Matches(reservation.Source, slot, swap.Schedule) && Matches(reservation.Return, returned, returned.Schedule);
    }

    private static bool Matches(ShiftSwapReturnCandidateDto saved, ScheduleSlotModel slot, ScheduleModel schedule)
        => saved.SlotId == slot.Id && saved.ScheduleId == slot.ScheduleId && saved.DayOfMonth == slot.DayOfMonth &&
            saved.Year == schedule.Year && saved.Month == schedule.Month && saved.FromTime == slot.FromTime && saved.ToTime == slot.ToTime;

    private static bool ContainsPeriod(ScheduleSlotModel slot, string? from, string? to)
        => ParseTimeMinutes(slot.FromTime) is { } start && ParseTimeMinutes(slot.ToTime) is { } end &&
            ParseTimeMinutes(from ?? slot.FromTime) is { } offeredStart && ParseTimeMinutes(to ?? slot.ToTime) is { } offeredEnd &&
            start <= offeredStart && offeredStart < offeredEnd && offeredEnd <= end;
}
