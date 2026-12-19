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
        Assert.Equal("default", await Read(phone1));
        Assert.Equal("001", await Save(phone1, "001"));
        Assert.Equal("001", await Read(phone2));
        Assert.Equal("default", await Read(otherPhone));

        // A supplied employeeId cannot select another account: only the authenticated claim is used.
        using (var spoofed = await phone2.PutAsJsonAsync(Route + "?employeeId=" + otherEmployee,
            new { themeId = "100", employeeId = otherEmployee }))
            Assert.Equal(HttpStatusCode.OK, spoofed.StatusCode);
        Assert.Equal("100", await Read(phone1));
        Assert.Equal("default", await Read(otherPhone));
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
        foreach (var id in Enumerable.Range(1, 100))
        {
            var key = id.ToString("D3", System.Globalization.CultureInfo.InvariantCulture);
            Assert.Equal(key, await Save(host.Client, key));
        }
        foreach (var invalid in new string?[] { null, "", "1", "00", "000", "101", "0100", "100 ", " DEFAULT", "Default", "abc", "\u0660\u0660\u0661", "#ffffff" })
        {
            using var response = await host.Client.PutAsJsonAsync(Route, new { themeId = invalid });
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        }
        Assert.Equal("100", await Read(host.Client));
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
        Assert.Equal(new[] { Migration }, await db.Database.GetPendingMigrationsAsync());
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
