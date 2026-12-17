namespace WebApi.Services;

public interface IScheduleWorksheetPdfRenderer
{
    byte[] Render(byte[] workbookBytes, DateTimeOffset generatedAtUtc, CancellationToken ct = default);
}
