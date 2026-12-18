using System.Text.Json.Serialization;

namespace WebApi.Contracts.AppActivity;

// Aggregate-only projection: operational settings and raw logs never belong in this contract.
public sealed record AppActivitySummaryDto(
    string Period, string TimeZone, DateTimeOffset? FromUtc, DateTimeOffset ToUtc,
    DateTimeOffset? PreviousFromUtc, DateTimeOffset? PreviousToUtc,
    AppActivityMetricsDto Metrics, AppActivityDeltaDto ChangePercent,
    IReadOnlyList<AppActivityPointDto> Series, AppActivityCoverageDto Coverage,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    IReadOnlyList<AppActivityPersonDto>? MostVisits,
    AppActivityComparisonDto? Comparison = null);

public sealed record AppActivityMetricsDto(
    long? Visits, long? Swaps, long? Corrections, long? TotalSeconds, long MeasuredSessions,
    double? MedianSeconds, long? MinSeconds, long? MaxSeconds, long? AutomaticModifications,
    long? ManualModifications, long? ScheduleModifications = null,
    long? SwapPublished = null, long? SwapAccepted = null, long? SwapRejectedOrCancelled = null,
    long? CorrectionAccepted = null, long? CorrectionRejectedOrCancelled = null);

public sealed record AppActivityDeltaDto(double? Visits, double? Swaps, double? Corrections,
    double? TotalSeconds, double? MedianSeconds, double? ScheduleModifications = null,
    double? AutomaticModifications = null, double? ManualModifications = null);

// A comparison has its own bounds and numerators. Neither side borrows all-time totals.
// Quality is per metric: complete = proven coverage, recorded = positive retained observations only.
public sealed record AppActivityComparisonDto(DateTimeOffset FromUtc, DateTimeOffset ToUtc,
    DateTimeOffset PreviousFromUtc, DateTimeOffset PreviousToUtc, AppActivityMetricsDto Metrics,
    AppActivityDeltaDto ChangePercent, AppActivityComparisonQualityDto Quality);

public sealed record AppActivityComparisonQualityDto(string? Visits, string? Swaps, string? Corrections,
    string? TotalSeconds, string? MedianSeconds, string? ScheduleModifications = null,
    string? AutomaticModifications = null, string? ManualModifications = null);

public sealed record AppActivityPointDto(DateTimeOffset FromUtc, DateTimeOffset ToUtc,
    long? Visits, double? MedianSeconds, long? Swaps, long? Corrections);

public sealed record AppActivityCoverageDto(DateTimeOffset? VisitsFromUtc,
    DateTimeOffset? SessionsFromUtc, DateTimeOffset? ModificationsFromUtc, bool IsPartial);

public sealed record AppActivityPersonDto(string Name, long Visits);
