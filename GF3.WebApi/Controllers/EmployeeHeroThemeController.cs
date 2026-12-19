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
public sealed class EmployeeHeroThemeController(AppDbContext db) : ControllerBase
{
    private const string DefaultTheme = "default";
    public sealed record Preference(string ThemeId);

    [HttpGet]
    public async Task<ActionResult<Preference>> Get(CancellationToken cancellationToken)
    {
        if (!TryEmployeeId(out var employeeId)) return Unauthorized();
        var theme = await db.EmployeeAccounts.Where(account => account.EmployeeId == employeeId)
            .Select(account => db.EmployeeHeroThemes.Where(row => row.AccountId == account.Id)
                .Select(row => row.ThemeId).FirstOrDefault() ?? DefaultTheme)
            .SingleOrDefaultAsync(cancellationToken);
        return theme is null ? Unauthorized() : Ok(new Preference(theme));
    }

    [HttpPut]
    public async Task<ActionResult<Preference>> Put(Preference preference, CancellationToken cancellationToken)
    {
        if (!TryEmployeeId(out var employeeId)) return Unauthorized();
        if (!IsCatalogTheme(preference.ThemeId))
        {
            ModelState.AddModelError("themeId", "Choose a theme from the schedule palette.");
            return ValidationProblem(statusCode: StatusCodes.Status400BadRequest, modelStateDictionary: ModelState);
        }

        // Resolve the account on the server and upsert atomically even on two devices' first save.
        var changed = await db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO employee_hero_theme (account_id, theme_id)
            SELECT id, {preference.ThemeId} FROM employee_account WHERE employee_id = {employeeId}
            ON CONFLICT(account_id) DO UPDATE SET theme_id = excluded.theme_id
            """, cancellationToken);
        return changed == 0 ? Unauthorized() : Ok(preference);
    }

    private bool TryEmployeeId(out int employeeId) =>
        int.TryParse(User.FindFirstValue("employee_id"), out employeeId) && employeeId > 0;

    private static bool IsCatalogTheme(string? id) => id == DefaultTheme ||
        (id is { Length: 3 } && id.All(char.IsAsciiDigit) &&
         string.CompareOrdinal(id, "001") >= 0 && string.CompareOrdinal(id, "100") <= 0);
}
