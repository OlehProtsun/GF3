using System.Globalization;
using System.Security.Claims;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using WebApi.Auth;

namespace WebApi.Controllers;

[ApiController]
[Route("api/employee/schedule/hero-theme")]
[Authorize(Roles = AuthRoles.Employee)]
[ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
public sealed class EmployeeHeroThemeController(AppDbContext db, TimeProvider clock) : ControllerBase
{
    private const string DefaultTheme = "default";
    private const string AutoTheme = "auto";
    // Stored only for accounts whose manual theme matched their regular Auto draw.
    private const string ShiftedAutoTheme = "auto+1";
    private const int CatalogCount = 162;
    private static readonly TimeZoneInfo Warsaw = TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw");
    public sealed record Preference(string ThemeId);
    public sealed record View(string ThemeId, string ActiveThemeId, string AutoThemeId, DateTimeOffset NextChangeAtUtc);

    [HttpGet]
    public async Task<ActionResult<View>> Get(CancellationToken cancellationToken)
    {
        if (!TryEmployeeId(out var employeeId)) return Unauthorized();
        // Missing preference means daily Auto without writing a row; stored "default" is manual GF Blue.
        var theme = await db.EmployeeAccounts.Where(account => account.EmployeeId == employeeId)
            .Select(account => db.EmployeeHeroThemes.Where(row => row.AccountId == account.Id)
                .Select(row => row.ThemeId).FirstOrDefault() ?? AutoTheme)
            .SingleOrDefaultAsync(cancellationToken);
        return theme is null ? Unauthorized() : Ok(Resolve(theme, employeeId, clock.GetUtcNow()));
    }

    [HttpPut]
    public async Task<ActionResult<View>> Put(Preference preference, CancellationToken cancellationToken)
    {
        if (!TryEmployeeId(out var employeeId)) return Unauthorized();
        if (!IsCatalogTheme(preference.ThemeId))
        {
            ModelState.AddModelError("themeId", "Choose a theme from the schedule palette.");
            return ValidationProblem(statusCode: StatusCodes.Status400BadRequest, modelStateDictionary: ModelState);
        }

        var now = clock.GetUtcNow();
        var regularDraw = Resolve(AutoTheme, employeeId, now).AutoThemeId;
        // Decide from the persisted preference at write time. Two devices enabling Auto
        // together keep the winner's choice; the response comes from that same statement.
        var stored = await db.Database.SqlQuery<string>($"""
            INSERT INTO employee_hero_theme (account_id, theme_id)
            SELECT id, {preference.ThemeId} FROM employee_account WHERE employee_id = {employeeId}
            ON CONFLICT(account_id) DO UPDATE SET theme_id = CASE
                WHEN excluded.theme_id <> {AutoTheme} THEN excluded.theme_id
                WHEN employee_hero_theme.theme_id IN ({AutoTheme}, {ShiftedAutoTheme}) THEN employee_hero_theme.theme_id
                WHEN employee_hero_theme.theme_id = {regularDraw} THEN {ShiftedAutoTheme}
                ELSE excluded.theme_id
            END
            RETURNING theme_id AS Value
            """).ToListAsync(cancellationToken);
        return stored.Count == 0 ? Unauthorized() : Ok(Resolve(stored.Single(), employeeId, now));
    }

    internal static View Resolve(string selected, int employeeId, DateTimeOffset now)
    {
        var day = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(now, Warsaw).DateTime);
        var next = TimeZoneInfo.ConvertTimeToUtc(day.AddDays(1).ToDateTime(TimeOnly.MinValue), Warsaw);
        // A stable shuffle per employee: no repeated theme until the whole catalog
        // has appeared, no consecutive duplicates at wrap, and no midnight database writes.
        Span<int> deck = stackalloc int[CatalogCount];
        for (var i = 0; i < deck.Length; i++) deck[i] = i + 1;
        uint state = unchecked((uint)employeeId * 2654435761u);
        for (var i = deck.Length - 1; i > 0; i--)
        {
            state = unchecked(1664525u * state + 1013904223u);
            var j = (int)(((ulong)state * (uint)(i + 1)) >> 32);
            (deck[i], deck[j]) = (deck[j], deck[i]);
        }
        var slot = day.DayNumber % CatalogCount;
        var regularDraw = deck[slot].ToString("D3", CultureInfo.InvariantCulture);
        var isAuto = selected is AutoTheme or ShiftedAutoTheme;
        var daily = selected == ShiftedAutoTheme || selected == regularDraw
            ? deck[(slot + 1) % CatalogCount].ToString("D3", CultureInfo.InvariantCulture)
            : regularDraw;
        return new(isAuto ? AutoTheme : selected, isAuto ? daily : selected, daily, next);
    }

    private bool TryEmployeeId(out int employeeId) =>
        int.TryParse(User.FindFirstValue("employee_id"), out employeeId) && employeeId > 0;

    private static bool IsCatalogTheme(string? id) => id is DefaultTheme or AutoTheme ||
        (id is { Length: 3 } && id.All(char.IsAsciiDigit) &&
         int.TryParse(id, NumberStyles.None, CultureInfo.InvariantCulture, out var n) && n is >= 1 and <= CatalogCount);
}
