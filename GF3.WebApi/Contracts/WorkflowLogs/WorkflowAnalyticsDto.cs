namespace WebApi.Contracts.WorkflowLogs;

public sealed record WorkflowAnalyticsDto(
    string Period, string TimeZone, DateTimeOffset? FromUtc, DateTimeOffset ToUtc,
    DateTimeOffset? RecordedDataFromUtc, bool IsLoggingEnabled, string LoggingAudience,
    long TotalVisits, IReadOnlyList<WorkflowAnalyticsPersonDto> People,
    IReadOnlyList<WorkflowAnalyticsPointDto> VisitsSeries, WorkflowAnalyticsCountsDto WorkflowCounts,
    WorkflowAnalyticsSessionsDto Sessions);

public sealed record WorkflowAnalyticsPersonDto(string ActorKey, string ActorRole, string ActorName, long Visits);
public sealed record WorkflowAnalyticsPointDto(DateTimeOffset FromUtc, DateTimeOffset ToUtc, long Visits);
public sealed record WorkflowAnalyticsCountsDto(long Swaps, long Corrections, long ManualShifts, long Vacations, long Availability, long Other);
public sealed record WorkflowAnalyticsSessionsDto(double? MedianSeconds, long MeasuredCount, DateTimeOffset? CoverageFromUtc);
