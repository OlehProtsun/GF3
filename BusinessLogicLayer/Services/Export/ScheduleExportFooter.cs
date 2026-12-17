using System.Globalization;

namespace BusinessLogicLayer.Services.Export;

public static class ScheduleExportFooter
{
    public const string Brand = "powered by app-gf.com";
    private static readonly TimeZoneInfo Warsaw = TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw");

    public static string FormatTimestamp(DateTimeOffset generatedAtUtc)
        => "schedule from: " + TimeZoneInfo.ConvertTime(generatedAtUtc, Warsaw)
            .ToString("dd.MM.yyyy - HH:mm", CultureInfo.InvariantCulture);
}
