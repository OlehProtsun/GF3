using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using BusinessLogicLayer.Security;
using DataAccessLayer.Models;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using PdfSharp.Pdf;
using PdfSharp.Pdf.IO;
using WebApi.Auth;
using WebApi.Controllers;
using WebApi.Infrastructure;
using WebApi.Middleware;

namespace GF3.Tests;

public sealed class AppActivityAuthorizationTests : IClassFixture<SchedulePdfFontFixture>
{
    private const string Summary = "/api/app-activity/summary";
    private const string Report = "/api/app-activity/export/pdf";
    private const string Custom = "?period=custom&from=2026-03-29&to=2026-03-29";
    private const string PrivateActor = "SyntheticPrivateRankingName";
    private const string PrivateAdmin = "SyntheticPrivateManagerName";
    private const string PrivateAction = "SyntheticPrivateWorkflowDetail";
    private static readonly string[] LegacyReads =
        ["/api/workflow-logs", "/api/workflow-logs/settings", "/api/workflow-logs/analytics"];
    private static readonly DateTimeOffset Now = new(2026, 3, 29, 21, 59, 0, TimeSpan.Zero);

    public AppActivityAuthorizationTests(SchedulePdfFontFixture fixture) { }

    [Theory]
    [InlineData(null, null, HttpStatusCode.Unauthorized)]
    [InlineData("worker", null, HttpStatusCode.Forbidden)]
    [InlineData("manager", "choose", HttpStatusCode.Forbidden)]
    [InlineData("system", "choose", HttpStatusCode.Forbidden)]
    public async Task SummaryAndReport_RejectAnonymousEmployeesAndUnselectedWorkspaces(
        string? username, string? mode, HttpStatusCode expected)
    {
        await using var fixture = await Fixture.CreateAsync();
        if (username is not null) await fixture.SignInAsync(username, mode);
        if (username == "worker")
            fixture.Client.DefaultRequestHeaders.Add("X-Is-System-Manager", "true");
        foreach (var route in new[] { Summary + Custom, Report + Custom + "&locale=en" })
        {
            using var response = await fixture.Client.GetAsync(route);
            Assert.Equal(expected, response.StatusCode);
            Assert.NotEqual("application/pdf", response.Content.Headers.ContentType?.MediaType);
            if (mode == ManagerWorkspaceModes.Choose)
                Assert.Equal("manager_workspace_mode_required", (await response.Content.ReadFromJsonAsync<JsonElement>())
                    .GetProperty("code").GetString());
        }
    }

    [Theory]
    [InlineData(ManagerWorkspaceModes.Pc)]
    [InlineData(ManagerWorkspaceModes.Phone)]
    public async Task ManagerSummary_OnlyDiffersBySystemRanking_AndLegacyReadsKeepTheirPolicy(string mode)
    {
        await using var fixture = await Fixture.CreateAsync();
        await fixture.SignInAsync("manager", mode);
        var manager = await ReadSummaryAsync(fixture.Client);
        Assert.Equal("custom", manager["period"]!.GetValue<string>());
        Assert.Equal("Europe/Warsaw", manager["timeZone"]!.GetValue<string>());
        Assert.Equal(new DateTimeOffset(2026, 3, 28, 23, 0, 0, TimeSpan.Zero), manager["fromUtc"]!.GetValue<DateTimeOffset>());
        Assert.Equal(Now, manager["toUtc"]!.GetValue<DateTimeOffset>());
        Assert.NotEmpty(manager["series"]!.AsArray());
        Assert.Equal(3L, manager["metrics"]!["visits"]!.GetValue<long>());
        var metrics = manager["metrics"]!.AsObject();
        foreach (var key in new[] { "swapPublished", "swapAccepted", "swapRejectedOrCancelled",
                     "correctionAccepted", "correctionRejectedOrCancelled" })
            Assert.True(metrics.ContainsKey(key), key);
        Assert.Equal(1L, metrics["swapRejectedOrCancelled"]!.GetValue<long>());
        AssertAggregateOnly(manager.ToJsonString());

        foreach (var route in LegacyReads)
        {
            using var response = await fixture.Client.GetAsync(route);
            Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
        }

        await fixture.SignInAsync("system", mode);
        var system = await ReadSummaryAsync(fixture.Client);
        Assert.Contains(PrivateActor, system["mostVisits"]!.ToJsonString(), StringComparison.Ordinal);
        Assert.True(system.Remove("mostVisits"));
        Assert.True(JsonNode.DeepEquals(manager, system), "Only the system-manager ranking may differ.");
        foreach (var route in LegacyReads)
        {
            using var response = await fixture.Client.GetAsync(route);
            Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        }

        using var settingsChange = await fixture.Client.PutAsJsonAsync("/api/workflow-logs/settings",
            new { isEnabled = true, audience = "all" });
        Assert.Equal(mode == ManagerWorkspaceModes.Pc ? HttpStatusCode.OK : HttpStatusCode.Forbidden, settingsChange.StatusCode);

        // A live signed access token must not preserve a revoked database privilege.
        await using (var db = fixture.Database.CreateContext())
        {
            (await db.ManagerAccounts.SingleAsync(account => account.Username == "system")).IsSystem = false;
            await db.SaveChangesAsync();
        }
        var demoted = await ReadSummaryAsync(fixture.Client);
        AssertAggregateOnly(demoted.ToJsonString());
        Assert.True(JsonNode.DeepEquals(manager, demoted));
        foreach (var route in LegacyReads)
        {
            using var response = await fixture.Client.GetAsync(route);
            Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
        }
    }

    [Theory]
    [InlineData("en", ManagerWorkspaceModes.Pc, "App activity")]
    [InlineData("pl", ManagerWorkspaceModes.Phone, "Aktywność w aplikacji")]
    [InlineData("uk", ManagerWorkspaceModes.Pc, "Активність у застосунку")]
    public async Task LocalizedReport_IsADownload_NoStore_AndIndependentOfRoleAndActorNames(
        string locale, string mode, string expectedTitle)
    {
        await using var fixture = await Fixture.CreateAsync();
        await fixture.SignInAsync("manager", mode);
        var regular = await ReadPdfAsync(fixture.Client, locale);
        Assert.Equal($"GF \u00b7 {expectedTitle}", regular.Title);

        await fixture.SignInAsync("system", mode);
        var system = await ReadPdfAsync(fixture.Client, locale);
        Assert.Equal(regular.Title, system.Title);
        Assert.Equal(regular.Text, system.Text);

        await using (var db = fixture.Database.CreateContext())
        {
            foreach (var entry in await db.WorkflowLogEntries.Where(entry => entry.ActorName == PrivateActor ||
                entry.ActorName == PrivateAdmin).ToListAsync())
                entry.ActorName = "Renamed";
            await db.SaveChangesAsync();
        }
        var renamed = await ReadPdfAsync(fixture.Client, locale);
        Assert.Equal(regular.Title, renamed.Title);
        Assert.Equal(regular.Text, renamed.Text);
    }

    [Theory]
    [InlineData("year")]
    [InlineData("all")]
    public async Task NewComparisonWindows_AggregateOnlyAndExportableInPhoneMode(string period)
    {
        await using var fixture = await Fixture.CreateAsync();
        await fixture.SignInAsync("manager", ManagerWorkspaceModes.Phone);
        using var summary = await fixture.Client.GetAsync(Summary + "?period=" + period);
        Assert.Equal(HttpStatusCode.OK, summary.StatusCode);
        Assert.True(summary.Headers.CacheControl?.NoStore == true);
        var raw = await summary.Content.ReadAsStringAsync();
        AssertAggregateOnly(raw);
        using var json = JsonDocument.Parse(raw);
        var snapshot = json.RootElement;
        var comparison = snapshot.GetProperty("comparison");
        var from = comparison.GetProperty("fromUtc").GetDateTimeOffset();
        var end = comparison.GetProperty("toUtc").GetDateTimeOffset();
        var previousEnd = comparison.GetProperty("previousToUtc").GetDateTimeOffset();
        Assert.True(from < end);
        Assert.True(previousEnd <= from);
        if (period == "all")
        {
            Assert.Equal(JsonValueKind.Null, snapshot.GetProperty("fromUtc").ValueKind);
            Assert.Equal(JsonValueKind.Null, snapshot.GetProperty("changePercent").GetProperty("visits").ValueKind);
            Assert.Equal(from, previousEnd);
        }
        else
        {
            Assert.Equal(new DateTimeOffset(2025, 12, 31, 23, 0, 0, TimeSpan.Zero), from);
        }
        using var pdf = await fixture.Client.GetAsync(Report + "?period=" + period + "&locale=pl");
        Assert.Equal(HttpStatusCode.OK, pdf.StatusCode);
        Assert.Equal("application/pdf", pdf.Content.Headers.ContentType?.MediaType);
        Assert.Equal("attachment", pdf.Content.Headers.ContentDisposition?.DispositionType);
        Assert.Equal($"GF-App-Activity-{period}-pl.pdf", AttachmentName(pdf));
        Assert.True(pdf.Headers.CacheControl?.NoStore == true);
        AssertAggregateOnly(Encoding.Latin1.GetString(await pdf.Content.ReadAsByteArrayAsync()));
    }

    [Fact]
    public async Task PdfValidatesBoundedPlotMaskWithoutChangingAuthorizationOrHeaders()
    {
        await using var fixture = await Fixture.CreateAsync();
        await fixture.SignInAsync("manager", ManagerWorkspaceModes.Phone);
        foreach (var query in new[] { "", "&series=none", "&series=visits,medianSeconds", "&series=swaps,corrections,medianSeconds,visits" })
        {
            using var response = await fixture.Client.GetAsync(Report + Custom + "&locale=en" + query);
            Assert.Equal(HttpStatusCode.OK, response.StatusCode);
            Assert.Equal("application/pdf", response.Content.Headers.ContentType?.MediaType);
            Assert.True(response.Headers.CacheControl?.NoStore == true);
            AssertAggregateOnly(Encoding.Latin1.GetString(await response.Content.ReadAsByteArrayAsync()));
        }
        foreach (var query in new[] { "&series=", "&series=%20", "&series=Visits", "&series=none,visits",
                     "&series=visits,visits", "&series=medianSession", "&series=visits&series=swaps",
                     "&series=visits,", "&series=" + new string('x', 100) })
        {
            using var response = await fixture.Client.GetAsync(Report + Custom + "&locale=en" + query);
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
            Assert.NotEqual("application/pdf", response.Content.Headers.ContentType?.MediaType);
            Assert.True(response.Headers.CacheControl?.NoStore == true);
        }
    }

    [Theory]
    [InlineData("?period=invented")]
    [InlineData("?period=custom")]
    [InlineData("?period=custom&from=2026-03-29&to=invalid")]
    [InlineData("?period=custom&from=2026-03-29&to=2026-03-28")]
    [InlineData("?period=custom&from=2026-03-29&to=2026-03-30")]
    [InlineData("?period=week&from=2026-03-29&to=2026-03-29")]
    public async Task SummaryAndPdf_BothRejectInvalidRanges(string query)
    {
        await using var fixture = await Fixture.CreateAsync();
        await fixture.SignInAsync("manager", ManagerWorkspaceModes.Phone);

        using var summary = await fixture.Client.GetAsync(Summary + query);
        using var report = await fixture.Client.GetAsync(Report + query + "&locale=en");
        Assert.Equal(HttpStatusCode.BadRequest, summary.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, report.StatusCode);
        Assert.NotEqual("application/pdf", report.Content.Headers.ContentType?.MediaType);
    }

    private static async Task<JsonObject> ReadSummaryAsync(HttpClient client)
    {
        using var response = await client.GetAsync(Summary + Custom);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("application/json", response.Content.Headers.ContentType?.MediaType);
        Assert.True(response.Headers.CacheControl?.NoStore == true);
        return (await response.Content.ReadFromJsonAsync<JsonObject>())!;
    }

    private static async Task<(string Title, string[] Text)> ReadPdfAsync(HttpClient client, string locale)
    {
        using var response = await client.GetAsync(Report + Custom + "&locale=" + locale);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("application/pdf", response.Content.Headers.ContentType?.MediaType);
        Assert.Equal("attachment", response.Content.Headers.ContentDisposition?.DispositionType);
        Assert.Equal($"GF-App-Activity-2026-03-29-2026-03-29-{locale}.pdf", AttachmentName(response));
        Assert.True(response.Headers.CacheControl?.NoStore == true);
        var bytes = await response.Content.ReadAsByteArrayAsync();
        Assert.StartsWith("%PDF-", Encoding.ASCII.GetString(bytes, 0, 5));
        AssertAggregateOnly(Encoding.Latin1.GetString(bytes));
        using var pdf = PdfReader.Open(new MemoryStream(bytes, writable: false), PdfDocumentOpenMode.Import);
        Assert.Equal("GF", pdf.Info.Author);
        Assert.Equal("GF", pdf.Info.Creator);
        Assert.NotEmpty(pdf.Pages.Cast<PdfPage>());
        var texts = pdf.Pages.Cast<PdfPage>().SelectMany(ScheduleWorksheetPdfRendererTests.ReadPageText).ToArray();
        Assert.NotEmpty(texts);
        AssertAggregateOnly(pdf.Info.Title + "\n" + string.Join('\n', texts));
        return (pdf.Info.Title, texts);
    }

    private static string? AttachmentName(HttpResponseMessage response) =>
        response.Content.Headers.ContentDisposition?.FileNameStar ??
        response.Content.Headers.ContentDisposition?.FileName?.Trim('"');

    private static void AssertAggregateOnly(string payload)
    {
        foreach (var forbidden in new[]
        {
            PrivateActor, PrivateAdmin, PrivateAction, "employee:1", "\"mostVisits\"", "\"people\"", "\"actorKey\"",
            "\"actorRole\"", "\"actorName\"", "\"actorId\"", "\"actorEmployeeId\"", "\"actorManagerId\"",
            "\"isLoggingEnabled\"", "\"loggingAudience\""
        })
            Assert.DoesNotContain(forbidden, payload, StringComparison.OrdinalIgnoreCase);
    }

    private sealed class Fixture(SqliteTestDatabase database, WebApplication app, HttpClient client) : IAsyncDisposable
    {
        public SqliteTestDatabase Database { get; } = database;
        public HttpClient Client { get; } = client;

        public static async Task<Fixture> CreateAsync()
        {
            var database = await SqliteTestDatabase.CreateAsync();
            var builder = WebApplication.CreateBuilder(new WebApplicationOptions { EnvironmentName = "Testing" });
            builder.Logging.ClearProviders();
            builder.Configuration.Sources.Clear();
            builder.Configuration.AddInMemoryCollection(new Dictionary<string, string?>
            {
                ["ConnectionStrings:Default"] = database.ConnectionString,
                ["Jwt:SigningKey"] = "synthetic-app-activity-test-signing-key-only",
            });
            builder.WebHost.UseUrls("http://127.0.0.1:0");
            builder.Services.AddWebApiCore(builder.Configuration, readEnvironmentVariable: _ => null);
            builder.Services.RemoveAll<IHostedService>();
            builder.Services.Replace(ServiceDescriptor.Singleton<TimeProvider>(new FixedClock()));
            builder.Services.AddControllers().AddApplicationPart(typeof(AuthController).Assembly);
            var app = builder.Build();
            try
            {
                var hasher = app.Services.GetRequiredService<IPasswordHasher>();
                await using (var db = database.CreateContext())
                {
                    var passwordHash = hasher.HashPassword("123456");
                    var employee = new EmployeeModel
                    {
                        FirstName = "Synthetic",
                        LastName = "Employee",
                        Account = new EmployeeAccountModel
                        {
                            Username = "worker",
                            PasswordHash = passwordHash,
                            PasswordUpdatedAtUtc = Now,
                        },
                    };
                    var system = new ManagerAccountModel
                    {
                        Username = "system", DisplayName = PrivateAdmin, IsSystem = true, PasswordHash = passwordHash,
                        PasswordUpdatedAtUtc = Now, CreatedAtUtc = Now, UpdatedAtUtc = Now,
                    };
                    db.Employees.Add(employee);
                    db.ManagerAccounts.AddRange(system, new ManagerAccountModel
                    {
                        Username = "manager", DisplayName = "Synthetic regular manager", PasswordHash = passwordHash,
                        PasswordUpdatedAtUtc = Now, CreatedAtUtc = Now, UpdatedAtUtc = Now,
                    });
                    await db.SaveChangesAsync();
                    db.WorkflowLogEntries.AddRange(
                        Visit(Now.AddHours(-2), employee.Id),
                        Visit(Now.AddHours(-1), employee.Id),
                        Visit(Now.AddDays(-1), employee.Id),
                        new WorkflowLogEntryModel
                        {
                            Action = $"Cancelled the shift swap from schedule \"{PrivateAction}\".",
                            ActorName = PrivateActor, ActorRole = AuthRoles.Employee,
                            ActorEmployeeId = employee.Id, OccurredAtUtc = Now.AddMinutes(-3),
                        },
                        new WorkflowLogEntryModel
                        {
                            Action = "Opened platform", ActorName = PrivateAdmin, ActorRole = AuthRoles.Manager,
                            ActorManagerId = system.Id, OccurredAtUtc = Now.AddMinutes(-2),
                        },
                        new WorkflowLogEntryModel
                        {
                            Action = PrivateAction, ActorName = PrivateActor, ActorRole = AuthRoles.Employee,
                            ActorEmployeeId = employee.Id, OccurredAtUtc = Now.AddMinutes(-6),
                        });
                    await db.SaveChangesAsync();
                }

                app.UseAuthentication();
                app.UseAuthorization();
                app.UseMiddleware<ApiExceptionMiddleware>();
                app.UseMiddleware<RegulationAcceptanceGuardMiddleware>();
                app.UseMiddleware<ManagerWorkspaceModeGuardMiddleware>();
                app.MapControllers();
                await app.StartAsync();
                return new Fixture(database, app, new HttpClient { BaseAddress = new Uri(app.Urls.Single()) });
            }
            catch
            {
                await app.DisposeAsync();
                await database.DisposeAsync();
                throw;
            }
        }

        private static WorkflowLogEntryModel Visit(DateTimeOffset at, int employeeId) => new()
        {
            Action = "Opened platform", ActorName = PrivateActor, ActorRole = AuthRoles.Employee,
            ActorEmployeeId = employeeId, OccurredAtUtc = at,
        };

        public async Task SignInAsync(string username, string? mode)
        {
            Client.DefaultRequestHeaders.Authorization = null;
            using var login = await Client.PostAsJsonAsync("/api/auth/login", new { username, password = "123456" });
            Assert.Equal(HttpStatusCode.OK, login.StatusCode);
            SetToken(await login.Content.ReadFromJsonAsync<JsonElement>(), mode is null ? null : ManagerWorkspaceModes.Choose);
            if (mode is ManagerWorkspaceModes.Pc or ManagerWorkspaceModes.Phone)
            {
                using var change = await Client.PostAsJsonAsync("/api/auth/manager-mode", new { mode });
                Assert.Equal(HttpStatusCode.OK, change.StatusCode);
                SetToken(await change.Content.ReadFromJsonAsync<JsonElement>(), mode);
            }
        }

        private void SetToken(JsonElement response, string? mode)
        {
            var session = response.GetProperty("session");
            Assert.Equal(mode, session.GetProperty("workspaceMode").GetString());
            Client.DefaultRequestHeaders.Authorization =
                new AuthenticationHeaderValue("Bearer", response.GetProperty("accessToken").GetString());
        }

        public async ValueTask DisposeAsync()
        {
            Client.Dispose();
            await app.DisposeAsync();
            await Database.DisposeAsync();
        }
    }

    private sealed class FixedClock : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => Now;
    }
}
