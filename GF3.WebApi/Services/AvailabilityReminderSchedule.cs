using WebApi.Contracts.EmployeeAvailability;

namespace WebApi.Services;

/// <summary>One shared schedule for the employee inbox and the push scanner.</summary>
internal static class AvailabilityReminderSchedule
{
    // Windows do not overlap: a delayed scan must not send a burst of old reminders.
    private static readonly (int Hours, int NextHours)[] Stages = [(24, 6), (6, 1), (1, 0)];

    public static IReadOnlyList<AvailabilityReminderDto> Build(
        string? publicationId, DateTimeOffset? eligibleAt, DateTimeOffset? visibleFrom,
        DateTimeOffset? visibleTo, DateTimeOffset? lastSubmission, bool hasFilledDay)
    {
        // Manager-created blank forms already have NONE rows for every day. An explicit
        // employee save of all NONE is a valid response, not an untouched form.
        if (lastSubmission.HasValue || hasFilledDay || string.IsNullOrEmpty(publicationId) ||
            eligibleAt is not { } start || visibleTo is not { } deadline) return [];
        if (visibleFrom is { } from && from > start) start = from;

        var reminders = new List<AvailabilityReminderDto>(Stages.Length);
        foreach (var (hours, nextHours) in Stages)
        {
            // At initial publication or late enrolment the opening notice is sufficient.
            if (deadline - start <= TimeSpan.FromHours(hours)) continue;
            reminders.Add(new(
                $"availability-reminder:{publicationId}:{deadline.UtcTicks}:{hours}",
                hours, deadline.AddHours(-hours), deadline.AddHours(-nextHours)));
        }
        return reminders;
    }
}
