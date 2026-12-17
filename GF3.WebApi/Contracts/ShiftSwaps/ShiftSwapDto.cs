using System.Text.Json.Serialization;

namespace WebApi.Contracts.ShiftSwaps;

public sealed class ShiftSwapDto
{
    public bool IsAwaitingManagerApproval { get; set; }
    public bool PickupApprovalPolicyApplies { get; set; }
    public bool RequiresManagerApproval { get; set; }
    public bool CanRequestManagerApproval { get; set; }
    public bool ApprovalPendingForCurrentEmployee { get; set; }
    public bool CanAcceptFull { get; set; }
    public List<ShiftSwapEligibleWindowDto> EligibleClaimWindows { get; set; } = [];
    public bool AllowPartialAcceptance { get; set; } = false;
    public string RequestKind { get; set; } = "give";
    public int? ReturnScheduleId { get; set; }
    public int? ReturnScheduleSlotId { get; set; }
    public string? ReturnScheduleName { get; set; }
    public string? ReturnShopName { get; set; }
    public int? ReturnYear { get; set; }
    public int? ReturnMonth { get; set; }
    public int? ReturnDayOfMonth { get; set; }
    public string? ReturnFromTime { get; set; }
    public string? ReturnToTime { get; set; }
    public double? ReturnShiftHours { get; set; }
    public ShiftSwapScheduleSnapshotDto? ReturnBeforeSnapshot { get; set; }
    public ShiftSwapScheduleSnapshotDto? ReturnAfterSnapshot { get; set; }
    public List<ShiftSwapPreviewMonthStatsDto>? CurrentEmployeeProjectedMonths { get; set; }
    public int Id { get; set; }
    public int ScheduleId { get; set; }
    public int ScheduleSlotId { get; set; }
    public string ScheduleName { get; set; } = string.Empty;
    public string ContainerName { get; set; } = string.Empty;
    public string ShopName { get; set; } = string.Empty;
    public int Year { get; set; }
    public int Month { get; set; }
    public int DayOfMonth { get; set; }
    public string FromTime { get; set; } = string.Empty;
    public string ToTime { get; set; } = string.Empty;
    public int? FromEmployeeId { get; set; }
    public string FromEmployeeName { get; set; } = string.Empty;
    public int? TargetEmployeeId { get; set; }
    public string? TargetEmployeeName { get; set; }
    public int? AcceptedByEmployeeId { get; set; }
    public string? AcceptedByEmployeeName { get; set; }
    public string Visibility { get; set; } = "public";
    public string Status { get; set; } = "open";
    public DateTimeOffset CreatedAtUtc { get; set; }
    public DateTimeOffset? RefreshedAtUtc { get; set; }
    public string? ManualOfferRefreshStatus { get; set; }
    public bool IsFinished { get; set; }
    public DateTimeOffset? AcceptedAtUtc { get; set; }
    public DateTimeOffset? CancelledAtUtc { get; set; }
    public DateTimeOffset? RejectedAtUtc { get; set; }
    public int? RejectedByEmployeeId { get; set; }
    public string? CancellationReason { get; set; }
    public DateTimeOffset? OverdueAtUtc { get; set; }
    public DateTimeOffset? AutoCancelAtUtc { get; set; }
    public DateTimeOffset? OverdueNotifiedAtUtc { get; set; }
    public DateTimeOffset? LifecycleObservedAtUtc { get; set; }
    public double ShiftHours { get; set; }
    public double CurrentEmployeeHoursBefore { get; set; }
    public double CurrentEmployeeHoursAfter { get; set; }
    public int CurrentEmployeeWorkDaysBefore { get; set; }
    public int CurrentEmployeeWorkDaysAfter { get; set; }
    public int CurrentEmployeeFreeDaysBefore { get; set; }
    public int CurrentEmployeeFreeDaysAfter { get; set; }
    public double FromEmployeeHoursBefore { get; set; }
    public double FromEmployeeHoursAfter { get; set; }
    public bool IsManagerCreated { get; set; }
    public int? ManualColumnId { get; set; }
    public string? ManualColumnName { get; set; }
    public bool IsCreatedByCurrentEmployee { get; set; }
    public bool IsScheduleLocked { get; set; }
    public bool CanAccept { get; set; }
    public string? AcceptanceUnavailableReason { get; set; }
    public bool CanReject { get; set; }
    public bool CanCancel { get; set; }
    public ShiftSwapScheduleSnapshotDto? BeforeSnapshot { get; set; }
    public ShiftSwapScheduleSnapshotDto? AfterSnapshot { get; set; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public List<ActiveGraphSwapCellDto>? ActiveGraphCells { get; set; }
}

public sealed record ActiveGraphSwapCellDto(int ScheduleId, int Year, int Month, int EmployeeId, int DayOfMonth, string Value);

public sealed class ShiftSwapScheduleSnapshotDto
{
    public List<ShiftSwapScheduleSnapshotRowDto> Rows { get; set; } = [];
}

public sealed class ShiftSwapScheduleSnapshotRowDto
{
    public int EmployeeId { get; set; }
    public string EmployeeName { get; set; } = string.Empty;
    public string Kind { get; set; } = "employee";
    public Dictionary<int, string> DayValues { get; set; } = [];
}
