using BusinessLogicLayer;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.AspNetCore.SpaServices.Extensions;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using WebApi.Infrastructure;
using WebApi.Middleware;
using WebApi.Realtime;
using WebApi.Services;

// Standalone candidate evidence extractor, with no configured database or hosted services.
if (args is ["--gfctl-v2-inspect-ef"])
{
    if (Environment.GetEnvironmentVariable("DOTNET_ENVIRONMENT") != "GfctlEvidenceLab" ||
        Environment.GetEnvironmentVariable("ASPNETCORE_ENVIRONMENT") != "GfctlEvidenceLab" ||
        Environment.GetEnvironmentVariable("GF3_CONNECTION_STRING") is not null)
        throw new InvalidOperationException("EF assembly extraction requires the dedicated isolated evidence lab.");
    GfctlEfCatalog.WriteIsolatedCatalog();
    return;
}
if (args is ["--gfctl-v2-lab-verify-restore", var labDirectory, var labSchema])
{
    await GfctlV2Startup.VerifyPrivateLabRestoreAsync(labDirectory, labSchema);
    return;
}
try
{
var verifyRestore = args is ["--gfctl-v2-verify-restore"];
var maintenanceMigration = args is ["--gf3-maintenance-migrate"];
var maintenanceHealth = args is ["--gf3-maintenance-health"];
var browserTest = args is ["--gf3-e2e"];
var builder = WebApplication.CreateBuilder(maintenanceMigration || maintenanceHealth || verifyRestore || browserTest ? [] : args);
var enrolled = builder.Environment.IsProduction() ? GfctlV2Startup.ReadEnrollment(GfctlV2Startup.EnrollmentFile) : null;
var v2 = GfctlV2Startup.Enabled(builder.Configuration["DatabaseStartup:Generation"], enrolled, builder.Environment.IsProduction());
GfctlV2Startup.CheckArguments(v2, args, builder.Environment.IsDevelopment());
if (v2 && builder.Environment.IsProduction())
    GfctlV2Startup.CheckVolume(GfctlV2Startup.EnrolledVolumeFile,GfctlV2Startup.VolumeMarkerFile);
var browserTestStartup = BrowserTestStartup.Configure(builder, browserTest);
if (maintenanceMigration || maintenanceHealth || verifyRestore || (v2 && !builder.Environment.IsDevelopment()))
{
    if (!builder.Environment.IsProduction() ||
        !builder.Configuration.GetValue<bool>("DatabaseStartup:RequireExistingDatabase") ||
        !builder.Configuration.GetValue<bool>("DatabaseStartup:BackupBeforeMigrate") ||
        builder.Configuration.GetConnectionString("Default") != "Data Source=/data/SQLite.db")
    {
        throw new InvalidOperationException("Maintenance requires the protected production SQLite configuration.");
    }
}

if (v2 && builder.Environment.IsDevelopment() && string.IsNullOrWhiteSpace(builder.Configuration.GetConnectionString("Default")))
    throw new InvalidOperationException("Opt-in v2 development requires an explicit existing SQLite path; no default database is initialized.");
if (v2 && !builder.Environment.IsDevelopment() && !File.Exists("/data/SQLite.db"))
    throw GfctlV2Startup.Refuse("DATABASE_MISSING", "Missing protected SQLite database; initial v2 enrollment is a separate operation.");

if (maintenanceHealth || verifyRestore)
{
    // The deployment engine also mounts the volume read-only. This host serves only health
    // and never registers the ordinary API routes or the application's background services.
    var connectionString = new SqliteConnectionStringBuilder
    {
        DataSource = v2 && maintenanceHealth ? GfctlV2Startup.FencedHealthContextDataSource
            : v2 ? "/data/SQLite.db" : "file:/data/SQLite.db?immutable=1",
        Mode = SqliteOpenMode.ReadOnly,
        Pooling = false,
    }.ToString();
    builder.Services.AddDbContext<AppDbContext>(options => options.UseSqlite(connectionString));
    var healthApp = builder.Build();
    if (v2)
    {
        await using var scope = healthApp.Services.CreateAsyncScope();
        var db = scope.ServiceProvider.GetRequiredService<AppDbContext>();
        var expected = GfctlV2Startup.RequiredDigest(builder.Configuration["DatabaseStartup:ExpectedSchemaSha256"], "expected schema");
        if (maintenanceHealth) await GfctlV2Startup.VerifyFencedMaintenanceHealthAsync(db, expected);
        else await GfctlV2Startup.VerifyAsync(db, "/data/SQLite.db", expected);
        if (verifyRestore)
        {
            Console.WriteLine("""{"gfctl":"v2","mode":"restore","schemaVerified":true,"workersStarted":false}""");
            await healthApp.DisposeAsync();
            return;
        }
    }
    healthApp.MapGet("/api/health", async (AppDbContext db, CancellationToken cancellationToken) =>
    {
        if (v2)
        {
            try
            {
                await GfctlV2Startup.VerifyFencedMaintenanceHealthAsync(db, builder.Configuration["DatabaseStartup:ExpectedSchemaSha256"]!, cancellationToken);
                return Results.Json(new { status = "ok", canConnect = true, schemaVerified = true, workersStarted = false });
            }
            catch (Exception ex) when (ex is InvalidOperationException or SqliteException or IOException)
            {
                // Never re-open an ineligible checkpoint to fill in a diagnostic field.
                return Results.Json(new { status = "unavailable", canConnect = false, schemaVerified = false }, statusCode:503);
            }
        }
        var canConnect = await db.Database.CanConnectAsync(cancellationToken) &&
            !(await db.Database.GetPendingMigrationsAsync(cancellationToken)).Any();
        return Results.Json(new { status = canConnect ? "ok" : "unavailable", canConnect },
            statusCode: canConnect ? 200 : 503);
    });
    await healthApp.RunAsync();
    return;
}
SchedulePdfFontResolver.ConfigureOnce(builder.Configuration["PdfExport:FontFilePath"]);
if (builder.Environment.IsProduction())
{
    builder.Logging.ClearProviders();
    builder.Logging.AddConsole();
}
builder.Services.AddWebApiCore(
    builder.Configuration,
    requireExplicitJwtSigningKey: builder.Environment.IsProduction(),
    enableEmployeeSwapLifecycle: !maintenanceMigration && !browserTest);
TrustedProxyConfiguration.Configure(builder.Services, builder.Configuration, builder.Environment.IsProduction());

var app = builder.Build();

browserTestStartup?.VerifyDatabase(app);
if (v2)
    await DatabaseMigrationStartup.StartV2Async(app, maintenanceMigration);
else
    await DatabaseMigrationStartup.ApplyAsync(app);
browserTestStartup?.MapReadiness(app);
if (maintenanceMigration)
{
    if (v2) Console.WriteLine("""{"gfctl":"v2","mode":"migrate","schemaVerified":true,"workersStarted":false}""");
    await app.DisposeAsync();
    return;
}
ConfigureCommonMiddleware(app);
ConfigureFrontendHosting(app);

app.Run();
}
catch (InvalidOperationException ex) when (ex.Data["gfctlStartupReason"] is string)
{
    Console.Error.WriteLine($"GFCTL_V2_REFUSED {ex.Data["gfctlStartupReason"]}");
    Environment.ExitCode = GfctlV2Startup.RefusedExit;
    return;
}

/// <summary>
/// Configures middleware shared by all environments.
/// API-only middleware is intentionally scoped to API routes so SPA requests keep their own flow.
/// </summary>
static void ConfigureCommonMiddleware(WebApplication app)
{
    if (app.Environment.IsProduction())
    {
        app.UseForwardedHeaders();
    }

    app.UseResponseCompression();

    if (app.Environment.IsDevelopment())
    {
        app.UseSwagger();
        app.UseSwaggerUI();
        app.UseCors("FrontendDev");
    }

    app.UseAuthentication();
    app.UseRateLimiter();
    app.UseAuthorization();

    app.UseWhen(
        context => StartupConfiguration.IsApiRequest(context.Request.Path),
        apiBranch =>
        {
            apiBranch.UseMiddleware<ApiExceptionMiddleware>();
            apiBranch.UseMiddleware<RegulationAcceptanceGuardMiddleware>();
            apiBranch.UseMiddleware<ManagerWorkspaceModeGuardMiddleware>();
            apiBranch.UseMiddleware<EmployeePresenceMiddleware>();
            apiBranch.UseMiddleware<AdminToolsGuardMiddleware>();
        });

    app.MapControllers();
    app.MapHub<EmployeePresenceHub>(EmployeePresenceHub.RoutePattern, options =>
    {
        options.CloseOnAuthenticationExpiration = true;
    });
}

/// <summary>
/// Configures how the frontend is served.
/// In development we proxy non-API requests to the Vite dev server; in production we serve the
/// built frontend files from <c>wwwroot</c>.
/// </summary>
static void ConfigureFrontendHosting(WebApplication app)
{
    if (app.Environment.IsDevelopment())
    {
        app.MapWhen(
            context => StartupConfiguration.ShouldUseSpaProxy(context.Request.Path),
            spaApp =>
            {
                spaApp.UseSpa(spa =>
                {
                    spa.Options.SourcePath = @"..\FrontEnd";
                    spa.UseProxyToSpaDevelopmentServer("http://localhost:5173");
                });
            });

        return;
    }

    app.UseDefaultFiles();
    app.UseStaticFiles(new StaticFileOptions
    {
        OnPrepareResponse = context => StartupConfiguration.ApplyFrontendCacheHeaders(context.Context, context.File.Name)
    });
    app.MapFallbackToFile("index.html", new StaticFileOptions
    {
        OnPrepareResponse = context => StartupConfiguration.ApplyFrontendCacheHeaders(context.Context, context.File.Name)
    });
}
