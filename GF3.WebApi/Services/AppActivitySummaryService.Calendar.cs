namespace WebApi.Services;

public sealed partial class AppActivitySummaryService
{
    internal const int MaximumCustomDays = 366;
    private const int RecentComparisonDays = 30;
    private const int MaximumBuckets = 96;
    private const string ZoneName = "Europe/Warsaw";
    private static readonly TimeZoneInfo Zone = TimeZoneInfo.FindSystemTimeZoneById(ZoneName);

    private readonly record struct Interval(DateTimeOffset Start, DateTimeOffset End);
    private sealed record ComparisonWindows(Interval Current, Interval Previous);
    private sealed record Selection(Interval? Current, ComparisonWindows? Comparison);

    private static DateOnly WarsawDate(DateTimeOffset at) => DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(at, Zone).DateTime);
    private static DateTimeOffset Midnight(DateOnly day) =>
        new(TimeZoneInfo.ConvertTimeToUtc(day.ToDateTime(TimeOnly.MinValue), Zone));

    private static DateTimeOffset AtLocal(DateTime local, TimeSpan referenceOffset)
    {
        local = DateTime.SpecifyKind(local, DateTimeKind.Unspecified);
        if (!Zone.IsAmbiguousTime(local)) return new(TimeZoneInfo.ConvertTimeToUtc(local, Zone));
        // If possible use the same occurrence of the repeated local hour as the current window.
        var offsets = Zone.GetAmbiguousTimeOffsets(local);
        var offset = offsets.Contains(referenceOffset) ? referenceOffset : offsets.Max();
        return new DateTimeOffset(local, offset).ToUniversalTime();
    }

    private static Selection SelectPeriod(string period, DateOnly? from, DateOnly? to, DateTimeOffset now)
    {
        var localNow = TimeZoneInfo.ConvertTime(now, Zone);
        var today = DateOnly.FromDateTime(localNow.DateTime);
        if (period != "custom" && (from.HasValue || to.HasValue))
            throw new ArgumentOutOfRangeException(nameof(from), "Dates are only allowed for a custom period.");
        if (period == "all")
        {
            // Complete local calendar days only, with no overlapping or partially elapsed day.
            var mid = Midnight(today.AddDays(-RecentComparisonDays));
            return new(null, new(new(mid, Midnight(today)),
                new(Midnight(today.AddDays(-2 * RecentComparisonDays)), mid)));
        }

        DateOnly start, endExclusive, previousStart;
        switch (period)
        {
            case "day":
                start = today; endExclusive = today.AddDays(1); previousStart = start.AddDays(-1); break;
            case "week":
                start = today.AddDays(-(((int)today.DayOfWeek + 6) % 7));
                endExclusive = start.AddDays(7); previousStart = start.AddDays(-7); break;
            case "month":
                start = new(today.Year, today.Month, 1);
                endExclusive = start.AddMonths(1); previousStart = start.AddMonths(-1); break;
            case "year":
                start = new(today.Year, 1, 1);
                endExclusive = start.AddYears(1); previousStart = start.AddYears(-1); break;
            case "custom":
                if (from is not { } first || to is not { } last || last < first || last > today ||
                    last == DateOnly.MaxValue || last.DayNumber - first.DayNumber >= MaximumCustomDays ||
                    first.DayNumber <= last.DayNumber - first.DayNumber + 1)
                    throw new ArgumentOutOfRangeException(nameof(from), "Select 1-366 calendar days up to today.");
                start = first; endExclusive = last.AddDays(1);
                previousStart = first.AddDays(-(last.DayNumber - first.DayNumber + 1)); break;
            default: throw new ArgumentOutOfRangeException(nameof(period), "Unsupported reporting period.");
        }

        var startUtc = Midnight(start);
        var previousStartUtc = Midnight(previousStart);
        var fullEnd = Midnight(endExclusive);
        if (fullEnd <= now)
        {
            var completed = new Interval(startUtc, fullEnd);
            return new(completed, new(completed, new(previousStartUtc, startUtc)));
        }

        // Match the number of completed Warsaw days followed by the same elapsed local wall time.
        // On March 30 vs a shorter February (or a leap year vs a shorter year), compare the first
        // N complete days of each window rather than borrowing dates from the current period.
        var selected = new Interval(startUtc, now);
        var days = today.DayNumber - start.DayNumber;
        var previousDays = start.DayNumber - previousStart.DayNumber;
        if (days >= previousDays)
            return new(selected, new(new(startUtc, Midnight(start.AddDays(previousDays))),
                new(previousStartUtc, startUtc)));

        var previousLocal = previousStart.AddDays(days).ToDateTime(TimeOnly.FromTimeSpan(localNow.TimeOfDay));
        var currentLocal = localNow.DateTime;
        // A missing DST wall-clock endpoint has no equivalent. Move both ends back to the last
        // common existing local minute instead of lengthening only one window or inventing samples.
        if (Zone.IsInvalidTime(previousLocal))
        {
            var gapTime = new TimeOnly(previousLocal.Hour, previousLocal.Minute);
            previousLocal = DateOnly.FromDateTime(previousLocal).ToDateTime(gapTime);
            currentLocal = today.ToDateTime(gapTime);
            while (Zone.IsInvalidTime(previousLocal) || Zone.IsInvalidTime(currentLocal))
            {
                previousLocal = previousLocal.AddMinutes(-1);
                currentLocal = currentLocal.AddMinutes(-1);
            }
        }
        var comparisonEnd = AtLocal(currentLocal, localNow.Offset);
        var previousEnd = AtLocal(previousLocal, localNow.Offset);
        return new(selected, comparisonEnd > startUtc && previousEnd > previousStartUtc
            ? new(new(startUtc, comparisonEnd), new(previousStartUtc, previousEnd)) : null);
    }

    private static List<Interval> CreateBuckets(Interval range, string period)
    {
        var buckets = new List<Interval>();
        var firstDate = WarsawDate(range.Start);
        var lastDate = WarsawDate(range.End);
        var days = lastDate.DayNumber - firstDate.DayNumber + 1;
        var months = (lastDate.Year - firstDate.Year) * 12 + lastDate.Month - firstDate.Month + 1;
        var hourly = period == "day" || (period == "custom" && firstDate == WarsawDate(range.End.AddTicks(-1)));
        for (var start = range.Start; start < range.End;)
        {
            var day = WarsawDate(start);
            DateTimeOffset next;
            if (hourly) next = start.AddHours(1); // real hours: 23/25 on DST transition days
            else if (period == "year") next = Midnight(new DateOnly(day.Year, day.Month, 1).AddMonths(1));
            else if (period != "all" && days <= MaximumBuckets) next = Midnight(day.AddDays(1));
            else if (period != "all" && days <= 7 * MaximumBuckets)
                next = Midnight(day.AddDays(7 - (((int)day.DayOfWeek + 6) % 7))); // next Monday
            else next = Midnight(new DateOnly(day.Year, day.Month, 1).AddMonths(Math.Max(1, (months + MaximumBuckets - 1) / MaximumBuckets)));
            if (next > range.End) next = range.End;
            buckets.Add(new(start, next));
            start = next;
        }
        return buckets;
    }
}
