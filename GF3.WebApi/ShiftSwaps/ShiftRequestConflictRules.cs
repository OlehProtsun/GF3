using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using Microsoft.EntityFrameworkCore;
using static WebApi.ShiftSwaps.ShiftSwapRules;

namespace WebApi.ShiftSwaps;

internal static class ShiftRequestConflictRules
{
    internal const string PendingSwap = "pending_swap";
    internal const string PendingCorrection = "pending_correction";
    internal const string PendingSwapMessage = "Resolve the pending swap first.";
    internal const string PendingCorrectionMessage = "Resolve the pending correction first.";

    internal sealed record Slot(int Id, int ScheduleId, int Year, int Month, int DayOfMonth,
        int? EmployeeId, string FromTime, string ToTime)
    {
        internal static Slot FromModel(ScheduleSlotModel slot) => new(slot.Id, slot.ScheduleId,
            slot.Schedule.Year, slot.Schedule.Month, slot.DayOfMonth, slot.EmployeeId, slot.FromTime, slot.ToTime);
    }

    internal sealed record Correction(int ScheduleId, int Year, int Month, int DayOfMonth, int EmployeeId,
        int? SlotId, ShiftCorrectionOperation Operation, string? OriginalFrom, string? OriginalTo,
        string? RequestedFrom, string? RequestedTo);

    internal static async Task<HashSet<int>> ReadReservedSlotIdsAsync(
        AppDbContext db, IEnumerable<int> slotIds, CancellationToken ct, int? excludedApprovalId = null)
    {
        var ids = slotIds.Distinct().ToArray();
        if (ids.Length == 0) return [];

        var offers = await db.ShiftSwapRequests.AsNoTracking().Where(item => item.Status == ShiftSwapStatus.Open &&
            ((item.ScheduleSlotId.HasValue && ids.Contains(item.ScheduleSlotId.Value)) ||
             (item.ReturnScheduleSlotId.HasValue && ids.Contains(item.ReturnScheduleSlotId.Value))))
            .Select(item => new { Source = item.ScheduleSlotId, Return = item.ReturnScheduleSlotId }).ToListAsync(ct);
        var approvals = await db.ContractShiftApprovalRequests.AsNoTracking().Where(item => item.Status == "pending" &&
            (excludedApprovalId == null || item.Id != excludedApprovalId) &&
            (ids.Contains(item.ScheduleSlotId) ||
             (item.ReturnScheduleSlotId.HasValue && ids.Contains(item.ReturnScheduleSlotId.Value))))
            .Select(item => new { Source = (int?)item.ScheduleSlotId, Return = item.ReturnScheduleSlotId }).ToListAsync(ct);
        return offers.Concat(approvals).SelectMany(item => new[] { item.Source, item.Return })
            .OfType<int>().Intersect(ids).ToHashSet();
    }

    internal static async Task<List<Correction>> ReadPendingCorrectionsAsync(AppDbContext db,
        IReadOnlyCollection<Slot> slots, IEnumerable<int?> recipients, CancellationToken ct)
    {
        if (slots.Count == 0) return [];
        var employeeIds = slots.Select(slot => slot.EmployeeId).Concat(recipients).OfType<int>().Distinct().ToArray();
        var years = slots.Select(slot => slot.Year).Distinct().ToArray();
        var months = slots.Select(slot => slot.Month).Distinct().ToArray();
        var days = slots.Select(slot => slot.DayOfMonth).Distinct().ToArray();

        return await db.ShiftCorrectionRequests.AsNoTracking().Where(item =>
                item.Status == ShiftCorrectionStatus.Pending && employeeIds.Contains(item.EmployeeId) &&
                years.Contains(item.Schedule.Year) && months.Contains(item.Schedule.Month) && days.Contains(item.DayOfMonth) &&
                item.Schedule.PublicationStatus == SchedulePublicationStatus.Public)
            .Select(item => new Correction(item.ScheduleId, item.Schedule.Year, item.Schedule.Month, item.DayOfMonth,
                item.EmployeeId, item.ScheduleSlotId, item.Operation, item.OriginalFromTime, item.OriginalToTime,
                item.RequestedFromTime, item.RequestedToTime)).ToListAsync(ct);
    }

    internal static bool BlocksOutgoing(IEnumerable<Correction> corrections, Slot slot)
        => corrections.Any(item => item.ScheduleId == slot.ScheduleId &&
            item.EmployeeId == slot.EmployeeId && item.DayOfMonth == slot.DayOfMonth &&
            (item.Operation == ShiftCorrectionOperation.RemoveShift || item.SlotId == slot.Id ||
             (item.OriginalFrom == slot.FromTime && item.OriginalTo == slot.ToTime)));

    internal static bool BlocksIncoming(IEnumerable<Correction> corrections, Slot slot, int? recipient, ShiftSwapPeriod period)
        => recipient is { } employeeId && IncomingReservations(corrections, slot, employeeId)
            .Any(reserved => ShiftSwapReservationRules.Overlaps(reserved, period));

    internal static IEnumerable<ShiftSwapPeriod> IncomingReservations(IEnumerable<Correction> corrections, Slot slot, int recipient)
        => corrections.Where(item => item.EmployeeId == recipient &&
            item.Year == slot.Year && item.Month == slot.Month && item.DayOfMonth == slot.DayOfMonth &&
            item.Operation == ShiftCorrectionOperation.ChangeTimes && item.OriginalFrom is null && item.OriginalTo is null &&
            item.RequestedFrom is not null && item.RequestedTo is not null)
            .Select(item => new ShiftSwapPeriod(item.RequestedFrom!, item.RequestedTo!));

    internal static async Task EnsureNoPendingCorrectionAsync(AppDbContext db, ScheduleSlotModel source,
        ShiftSwapPeriod period, int? recipient, CancellationToken ct,
        ScheduleSlotModel? returned = null, ShiftSwapPeriod? returnPeriod = null, int? returnRecipient = null)
    {
        var outgoing = Slot.FromModel(source);
        var returnSlot = returned is not null ? Slot.FromModel(returned) : null;
        var corrections = await ReadPendingCorrectionsAsync(db, returnSlot is null ? [outgoing] : [outgoing, returnSlot],
            [recipient, returnRecipient], ct);
        if (BlocksOutgoing(corrections, outgoing) || BlocksIncoming(corrections, outgoing, recipient, period) ||
            (returnSlot is not null && returnPeriod is { } back &&
                (BlocksOutgoing(corrections, returnSlot) || BlocksIncoming(corrections, returnSlot, returnRecipient, back))))
        {
            throw new ContractShiftConflictException(PendingCorrection, PendingCorrectionMessage);
        }
    }
}
