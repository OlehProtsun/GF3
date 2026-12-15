using DataAccessLayer.Models;
using DataAccessLayer.Models.Enums;

namespace WebApi.ShiftSwaps;

internal static class EmployeeSwapDeadlines
{
    internal const string DeadlineCode = "SWAP_OFFER_DEADLINE_PASSED";
    internal const string DeadlineMessage = "The automatic cancellation deadline has passed for this shift.";
    internal const string AutoCancellationReason = "overdue_auto_cancel";

    private static readonly TimeZoneInfo Warsaw = TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw");

    internal static DateOnly WarsawDate(DateTimeOffset utc)
        => DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(utc, Warsaw).DateTime);

    internal static DateTime RolloutDeadline(DateTimeOffset activatedAt)
    {
        var local = TimeZoneInfo.ConvertTime(activatedAt, Warsaw).DateTime.AddDays(7);
        // Keep the same Warsaw wall-clock time when possible, including across offset changes.
        if (Warsaw.IsInvalidTime(local))
            local = local.AddHours(1);
        return TimeZoneInfo.ConvertTimeToUtc(local, Warsaw);
    }

    internal static bool TryGet(ScheduleSlotModel slot, out DateTime overdueAt, out DateTime deadline)
        => TryGet(slot.Schedule.Year, slot.Schedule.Month, slot.DayOfMonth, out overdueAt, out deadline);

    internal static bool TryGet(int year, int month, int day, out DateTime overdueAt, out DateTime deadline)
    {
        overdueAt = default;
        deadline = default;
        if (year is < 1 or > 9999 || month is < 1 or > 12 || day < 1 || day > DateTime.DaysInMonth(year, month))
            return false;
        var shift = new DateOnly(year, month, day);
        if (shift.DayNumber > DateOnly.MaxValue.DayNumber - 8) return false;
        overdueAt = TimeZoneInfo.ConvertTimeToUtc(shift.AddDays(1).ToDateTime(TimeOnly.MinValue), Warsaw);
        deadline = TimeZoneInfo.ConvertTimeToUtc(shift.AddDays(8).ToDateTime(TimeOnly.MinValue), Warsaw);
        return true;
    }

    internal static bool AppliesTo(ShiftSwapRequestModel offer)
        => offer.Visibility == ShiftSwapVisibility.Public && !offer.IsManagerCreated;

    internal static bool TryGet(ShiftSwapRequestModel offer, out DateTime overdueAt, out DateTime deadline)
    {
        overdueAt = default;
        deadline = default;
        if (!AppliesTo(offer) || offer.Status != ShiftSwapStatus.Open || offer.FromEmployee is not { IsDeleted: false } ||
            offer.ScheduleSlot is not { } slot || !TryGet(slot, out overdueAt, out deadline))
            return false;
        deadline = EffectiveDeadline(deadline, offer.AutoCancelAtUtc);
        return true;
    }

    internal static DateTime EffectiveDeadline(DateTime ordinary, DateTime? rollout)
        => rollout is { } stored && stored > ordinary ? DateTime.SpecifyKind(stored, DateTimeKind.Utc) : ordinary;
}
