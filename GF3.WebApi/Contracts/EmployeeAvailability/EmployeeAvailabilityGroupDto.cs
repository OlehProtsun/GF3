using WebApi.Contracts.AvailabilityGroups.Slots;

namespace WebApi.Contracts.EmployeeAvailability;

public sealed record AvailabilityReminderDto(
    string NotificationId, int Hours, DateTimeOffset OccurredAtUtc, DateTimeOffset ExpiresAtUtc);

/// <summary>
/// Employee-scoped representation of one published availability group.
/// </summary>
public sealed class EmployeeAvailabilityGroupDto
{
    public bool IsAutomatic { get; set; }

    public int Id { get; set; }

    public string Name { get; set; } = string.Empty;

    public int Year { get; set; }

    public int Month { get; set; }

    public DateTimeOffset? VisibleFromUtc { get; set; }

    public DateTimeOffset? VisibleToUtc { get; set; }

    public DateTimeOffset? PublishedAtUtc { get; set; }
    public string? NotificationId { get; set; }
    public DateTimeOffset? NotificationOccurredAtUtc { get; set; }

    public IReadOnlyList<AvailabilityReminderDto> Reminders { get; set; } = [];

    public bool CanSubmit { get; set; }

    public bool IsEditLocked { get; set; }

    public string? EditLockedBy { get; set; }

    public DateTimeOffset? EmployeeLastModifiedAtUtc { get; set; }

    public IReadOnlyList<AvailabilitySlotDto> Slots { get; set; } = Array.Empty<AvailabilitySlotDto>();
    public IReadOnlyList<EmployeeAvailabilityMemberDto> Members { get; set; } = Array.Empty<EmployeeAvailabilityMemberDto>();
}
