using System.Globalization;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using WebApi.Auth;
using WebApi.Contracts.AppActivity;
using WebApi.Services;

namespace WebApi.Controllers;

[ApiController]
[Route("api/app-activity")]
[Authorize(Roles = AuthRoles.Manager)]
[ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
public sealed class AppActivityController(AppActivitySummaryService analytics, IAuthorizationService authorization,
    AppActivityPdfRenderer pdf) : ControllerBase
{
    [HttpGet("summary")]
    [ProducesResponseType<AppActivitySummaryDto>(StatusCodes.Status200OK)]
    public async Task<ActionResult<AppActivitySummaryDto>> Summary(CancellationToken ct,
        [FromQuery] string period = "week", [FromQuery] string? from = null, [FromQuery] string? to = null)
    {
        if (!TryRange(period, from, to, out var start, out var end))
            return InvalidRange();
        var systemManager = (await authorization.AuthorizeAsync(User, AuthPolicies.SystemManager)).Succeeded;
        try { return Ok(await analytics.ReadAsync(period, start, end, systemManager, ct)); }
        catch (ArgumentOutOfRangeException) { return InvalidRange(); }
    }

    [HttpGet("export/pdf")]
    [ProducesResponseType(typeof(FileContentResult), StatusCodes.Status200OK, "application/pdf")]
    public async Task<IActionResult> Pdf(CancellationToken ct, [FromQuery] string period = "week",
        [FromQuery] string? from = null, [FromQuery] string? to = null, [FromQuery] string locale = "en",
        [FromQuery] string? series = null)
    {
        if (!TryRange(period, from, to, out var start, out var end)) return InvalidRange();
        if (locale is not ("uk" or "pl" or "en")) return BadRequest(new ProblemDetails
            { Title = "Unsupported report language.", Detail = "Use uk, pl or en.", Status = 400 });
        if ((HttpContext is { } context && context.Request.Query.TryGetValue(nameof(series), out var requested)
                && (requested.Count != 1 || series is null)) || !TrySeries(series, out var selected))
            return BadRequest(new ProblemDetails
                { Title = "Invalid report chart series.", Detail = "Use a comma-separated subset of visits, medianSeconds, swaps and corrections, or none.", Status = 400 });
        AppActivitySummaryDto result;
        try { result = await analytics.ReadAsync(period, start, end, false, ct); }
        catch (ArgumentOutOfRangeException) { return InvalidRange(); }
        var filename = period == "custom" ? $"GF-App-Activity-{from}-{to}-{locale}.pdf"
            : $"GF-App-Activity-{period}-{locale}.pdf";
        return File(pdf.Render(result, locale, ct, selected), "application/pdf", filename);
    }

    private static bool TrySeries(string? value, out AppActivitySeries selected)
    {
        selected = value is null ? AppActivitySeries.All : AppActivitySeries.None;
        if (value is null or "none") return true;
        if (value.Length > 40) return false;
        foreach (var token in value.Split(','))
        {
            var next = token switch
            {
                "visits" => AppActivitySeries.Visits,
                "medianSeconds" => AppActivitySeries.MedianSession,
                "swaps" => AppActivitySeries.Swaps,
                "corrections" => AppActivitySeries.Corrections,
                _ => AppActivitySeries.None,
            };
            if (next == AppActivitySeries.None || (selected & next) != 0) return false;
            selected |= next;
        }
        return true;
    }

    private static bool TryRange(string period, string? from, string? to, out DateOnly? start, out DateOnly? end)
    {
        start = end = null;
        if (period != "custom") return period is ("day" or "week" or "month" or "year" or "all") && from is null && to is null;
        if (!DateOnly.TryParseExact(from, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var first)
            || !DateOnly.TryParseExact(to, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var last)
            || last < first || last.DayNumber - first.DayNumber >= 366) return false;
        start = first; end = last;
        return true;
    }

    private BadRequestObjectResult InvalidRange() => BadRequest(new ProblemDetails
    {
        Status = 400, Title = "Invalid activity period.",
        Detail = "Choose day, week, month, year, all, or custom. Custom requires past or current Warsaw dates from and to (yyyy-MM-dd), up to 366 days inclusive."
    });
}
