using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using DataAccessLayer.Models;
using GF3.Tests.Infrastructure;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace GF3.Tests;

public sealed class EmployeeHeroThemeTests
{
    private const string Route = "/api/employee/schedule/hero-theme";
    private const string Previous = "20261218190000_AddScheduleModificationEvents";
    private const string Migration = "20261219160000_AddEmployeeHeroThemes";

    [Fact]
    public async Task TwoPhonesShareAnAccountTheme_ButOtherEmployeesCannotReadOrOverwriteIt()
    {
        await using var host = await ManagerWorkspaceTestHost.CreateAsync();
        int otherEmployee;
        await using (var db = host.Database.CreateContext())
        {
            var template = await db.EmployeeAccounts.AsNoTracking().SingleAsync();
            var other = TestDataFactory.CreateDalEmployee();
            other.Account = new EmployeeAccountModel
            {
                Username = "worker2", PasswordHash = template.PasswordHash,
                PasswordUpdatedAtUtc = template.PasswordUpdatedAtUtc,
            };
            db.Employees.Add(other);
            await db.SaveChangesAsync();
            otherEmployee = other.Id;
        }
        using var phone1 = await SignIn(host, "employee");
        using var phone2 = await SignIn(host, "employee");
        using var otherPhone = await SignIn(host, "worker2");
        Assert.Equal("auto", await Read(phone1));
        Assert.Equal("001", await Save(phone1, "001"));
        Assert.Equal("001", await Read(phone2));
        Assert.Equal("auto", await Read(otherPhone));

        // A supplied employeeId cannot select another account: only the authenticated claim is used.
        using (var spoofed = await phone2.PutAsJsonAsync(Route + "?employeeId=" + otherEmployee,
            new { themeId = "162", employeeId = otherEmployee }))
            Assert.Equal(HttpStatusCode.OK, spoofed.StatusCode);
        Assert.Equal("162", await Read(phone1));
        Assert.Equal("auto", await Read(otherPhone));
        Assert.Equal("097", await Save(otherPhone, "097"));
        Assert.Equal("default", await Save(phone1, "default"));
        Assert.Equal("default", await Read(phone2));
        Assert.Equal("097", await Read(otherPhone));
        await using var verify = host.Database.CreateContext();
        Assert.Equal(2, await verify.EmployeeHeroThemes.CountAsync());
    }

    [Fact]
    public async Task OnlyCatalogIdsAreAccepted_AndBadRequestsDoNotChangeTheSavedTheme()
    {
        await using var host = await ManagerWorkspaceTestHost.CreateAsync();
        await host.Login("employee");
        foreach (var id in Enumerable.Range(1, 162))
        {
            var key = id.ToString("D3", System.Globalization.CultureInfo.InvariantCulture);
            Assert.Equal(key, await Save(host.Client, key));
            if (id >= 101) Assert.Equal(key, await Read(host.Client));
        }
        foreach (var invalid in new string?[] { null, "", "1", "00", "000", "163", "999", "0100", "100 ", " DEFAULT", "Default", "auto+1", "abc", "\u0660\u0660\u0661", "#ffffff" })
        {
            using var response = await host.Client.PutAsJsonAsync(Route, new { themeId = invalid });
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        }
        Assert.Equal("162", await Read(host.Client));
    }

    [Fact]
    public async Task AuthenticationAndEmployeeRoleAreRequiredForBothEndpoints()
    {
        await using var host = await ManagerWorkspaceTestHost.CreateAsync();
        await CheckStatus(HttpStatusCode.Unauthorized);
        await host.Login("manager");
        await host.Exchange("pc");
        await CheckStatus(HttpStatusCode.Forbidden);

        async Task CheckStatus(HttpStatusCode expected)
        {
            using var get = await host.Client.GetAsync(Route);
            using var put = await host.Client.PutAsJsonAsync(Route, new { themeId = "008" });
            Assert.Equal(expected, get.StatusCode);
            Assert.Equal(expected, put.StatusCode);
        }
    }

    [Fact]
    public async Task UpgradeFromProd2IsAdditive_DefaultsLazily_AndPreservesExistingAccountsOnRollback()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var migrator = db.GetService<IMigrator>();
        await migrator.MigrateAsync(Previous);
        var employee = TestDataFactory.CreateDalEmployee();
        employee.Account = new EmployeeAccountModel { Username = "legacy", PasswordHash = "test", Language = "uk" };
        db.Employees.Add(employee);
        await db.SaveChangesAsync();
        var accountId = employee.Account.Id;
        Assert.Equal(new[] { Migration }, (await db.Database.GetPendingMigrationsAsync())
            .TakeWhile(id => string.CompareOrdinal(id, Migration) <= 0));
        await migrator.MigrateAsync(Migration);
        Assert.False(db.Database.HasPendingModelChanges());
        Assert.Empty(await db.EmployeeHeroThemes.ToArrayAsync());
        db.EmployeeHeroThemes.Add(new EmployeeHeroTheme { AccountId = accountId, ThemeId = "008" });
        await db.SaveChangesAsync();
        await migrator.MigrateAsync(Previous);
        db.ChangeTracker.Clear();
        var account = await db.EmployeeAccounts.SingleAsync();
        Assert.Equal((accountId, "legacy", "uk"), (account.Id, account.Username, account.Language));
        await migrator.MigrateAsync(Migration);
        db.EmployeeHeroThemes.Add(new EmployeeHeroTheme { AccountId = accountId, ThemeId = "008" });
        await db.SaveChangesAsync();
        await db.EmployeeAccounts.Where(row => row.Id == accountId).ExecuteDeleteAsync();
        Assert.Empty(await db.EmployeeHeroThemes.AsNoTracking().ToArrayAsync());
    }

    private sealed class ThemeClock(DateTimeOffset instant) : TimeProvider
    {
        public DateTimeOffset Now { get; set; } = instant;
        public override DateTimeOffset GetUtcNow() => Now;
    }

    [Fact]
    public async Task MissingPreferenceIsDailyAutoAcrossDevicesWithoutWrites_ExplicitBlueStaysManual()
    {
        var clock = new ThemeClock(DateTimeOffset.Parse("2026-03-28T22:59:59Z"));
        await using var host = await ManagerWorkspaceTestHost.CreateAsync(clock);
        using var phone1 = await SignIn(host, "employee");
        using var phone2 = await SignIn(host, "employee");
        await using var db = host.Database.CreateContext();

        var today = await View(phone1);
        Assert.Equal("auto", today.ThemeId);
        Assert.Matches("^[0-9]{3}$", today.ActiveThemeId);
        Assert.Equal(today.AutoThemeId, today.ActiveThemeId);
        Assert.Equal(today, await View(phone2));
        Assert.Equal(DateTimeOffset.Parse("2026-03-28T23:00:00Z"), today.NextChangeAtUtc);
        clock.Now = today.NextChangeAtUtc;
        var tomorrow = await View(phone2);
        Assert.Equal("auto", tomorrow.ThemeId);
        Assert.NotEqual(today.ActiveThemeId, tomorrow.ActiveThemeId);
        Assert.Equal(tomorrow, await View(phone1));
        Assert.False(await db.EmployeeHeroThemes.AnyAsync());

        Assert.Equal("default", await Save(phone1, "default"));
        clock.Now = tomorrow.NextChangeAtUtc;
        var blue = await View(phone2);
        Assert.Equal(("default", "default"), (blue.ThemeId, blue.ActiveThemeId));
        Assert.Equal("default", (await db.EmployeeHeroThemes.AsNoTracking().SingleAsync()).ThemeId);
    }

    [Fact]
    public async Task AutoIsStoredOnce_FollowsBothDevices_RollsAtWarsawMidnight_AndCanBeDisabled()
    {
        var clock = new ThemeClock(DateTimeOffset.Parse("2026-03-28T22:59:59Z"));
        await using var host = await ManagerWorkspaceTestHost.CreateAsync(clock);
        using var phone1 = await SignIn(host, "employee");
        using var phone2 = await SignIn(host, "employee");
        Assert.Equal("default", await Save(phone1, "default"));
        var manual = await View(phone1);
        Assert.Equal("default", manual.ActiveThemeId);
        using (var response = await phone1.PutAsJsonAsync(Route, new { themeId = "auto", activeThemeId = "999" }))
        {
            response.EnsureSuccessStatusCode();
            var saved = await response.Content.ReadFromJsonAsync<WebApi.Controllers.EmployeeHeroThemeController.View>();
            Assert.Equal(("auto", manual.AutoThemeId), (saved!.ThemeId, saved.ActiveThemeId));
        }
        var sameDay = await View(phone2);
        Assert.Equal(manual.AutoThemeId, sameDay.ActiveThemeId);
        Assert.Equal(DateTimeOffset.Parse("2026-03-28T23:00:00Z"), sameDay.NextChangeAtUtc);
        clock.Now = sameDay.NextChangeAtUtc;
        var after = await View(phone1);
        Assert.NotEqual(sameDay.ActiveThemeId, after.ActiveThemeId);
        Assert.Equal(after.ActiveThemeId, (await View(phone2)).ActiveThemeId);
        Assert.Equal(TimeSpan.FromHours(23), after.NextChangeAtUtc - clock.Now);
        await using var db = host.Database.CreateContext();
        Assert.Equal("auto", (await db.EmployeeHeroThemes.AsNoTracking().SingleAsync()).ThemeId);
        Assert.Equal("100", await Save(phone2, "100"));
        var confirmed = await View(phone1);
        Assert.Equal("100", confirmed.ActiveThemeId);
        Assert.NotEqual(confirmed.ActiveThemeId, confirmed.AutoThemeId);
    }

    [Fact]
    public async Task AutoPreviewAndApplyDifferWhenManualMatchesDailyDraw_AndShiftPersistsAcrossDevices()
    {
        var clock = new ThemeClock(DateTimeOffset.Parse("2026-03-28T22:59:59Z"));
        await using var host = await ManagerWorkspaceTestHost.CreateAsync(clock);
        using var phone1 = await SignIn(host, "employee");
        using var phone2 = await SignIn(host, "employee");
        var regular = await View(phone1);
        Assert.Equal(regular.AutoThemeId, await Save(phone1, regular.AutoThemeId));
        var preview = await View(phone1);
        Assert.Equal(regular.AutoThemeId, preview.ActiveThemeId);
        Assert.NotEqual(preview.ActiveThemeId, preview.AutoThemeId);
        await Task.WhenAll(new[] { Save(phone1, "auto"), Save(phone2, "auto") });
        var enabled = await View(phone2);
        Assert.Equal(("auto", preview.AutoThemeId, preview.AutoThemeId), (enabled.ThemeId, enabled.ActiveThemeId, enabled.AutoThemeId));
        Assert.Equal(enabled, await View(phone1));

        await using var db = host.Database.CreateContext();
        Assert.Equal("auto+1", (await db.EmployeeHeroThemes.AsNoTracking().SingleAsync()).ThemeId);
        clock.Now = enabled.NextChangeAtUtc;
        var tomorrow = await View(phone1);
        Assert.NotEqual(enabled.ActiveThemeId, tomorrow.ActiveThemeId);
        Assert.Equal(tomorrow, await View(phone2));
        Assert.Equal("auto+1", (await db.EmployeeHeroThemes.AsNoTracking().SingleAsync()).ThemeId);
    }

    [Fact]
    public void AutoVisitsEveryNumberedThemeBeforeRepeatingAndUsesDistinctAccountSequences()
    {
        var day = DateTimeOffset.Parse("2026-10-24T12:00:00Z");
        string[] Cycle(int employee) => Enumerable.Range(0, 163)
            .Select(i => WebApi.Controllers.EmployeeHeroThemeController.Resolve("auto", employee, day.AddDays(i)).ActiveThemeId)
            .ToArray();
        var cycle = Cycle(11);
        Assert.Equal(cycle, Cycle(11));
        Assert.False(cycle.SequenceEqual(Cycle(12)));
        Assert.Equal(162, cycle.Take(162).Distinct().Count());
        Assert.All(cycle, id => Assert.InRange(int.Parse(id), 1, 162));
        Assert.Equal(cycle[0], cycle[^1]);
        Assert.NotEqual(cycle[^2], cycle[^1]);
        var autumnMidnight = DateTimeOffset.Parse("2026-10-24T22:00:00Z");
        Assert.Equal(TimeSpan.FromHours(25),
            WebApi.Controllers.EmployeeHeroThemeController.Resolve("auto", 11, autumnMidnight).NextChangeAtUtc - autumnMidnight);
    }

    private static async Task<WebApi.Controllers.EmployeeHeroThemeController.View> View(HttpClient phone) =>
        (await phone.GetFromJsonAsync<WebApi.Controllers.EmployeeHeroThemeController.View>(Route))!;

    private static async Task<HttpClient> SignIn(ManagerWorkspaceTestHost host, string username)
    {
        var client = new HttpClient { BaseAddress = host.Client.BaseAddress };
        using var response = await client.PostAsJsonAsync("/api/auth/login", new { username, password = "123456" });
        response.EnsureSuccessStatusCode();
        var login = await response.Content.ReadFromJsonAsync<JsonElement>();
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", login.GetProperty("accessToken").GetString());
        return client;
    }

    private static async Task<string?> Read(HttpClient client)
    {
        using var response = await client.GetAsync(Route);
        response.EnsureSuccessStatusCode();
        Assert.True(response.Headers.CacheControl?.NoStore == true);
        return (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("themeId").GetString();
    }

    private static async Task<string?> Save(HttpClient client, string id)
    {
        using var response = await client.PutAsJsonAsync(Route, new { themeId = id });
        response.EnsureSuccessStatusCode();
        return (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("themeId").GetString();
    }
}
