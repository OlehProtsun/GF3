using System.Security.Claims;
using DataAccessLayer.Administration;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore;
using WebApi.Auth;
using WebApi.Realtime;

namespace WebApi.Services;

public interface IWorkflowLogService
{
    Task<WorkflowLogEntryModel> LogAsync(
        ClaimsPrincipal user,
        string action,
        CancellationToken cancellationToken = default);

    Task<WorkflowLogEntryModel> LogAsync(
        ClaimsPrincipal user,
        string action,
        string? launchMode,
        CancellationToken cancellationToken)
        => LogAsync(user, action, cancellationToken);

    Task<WorkflowLogEntryModel> LogAsync(
        string actorRole,
        string actorName,
        int? actorEmployeeId,
        string action,
        CancellationToken cancellationToken = default);

    Task<IReadOnlyList<WorkflowLogEntryModel>> GetRecentAsync(CancellationToken cancellationToken = default);

    Task<WorkflowLogSettingsModel> GetSettingsAsync(CancellationToken cancellationToken = default);

    Task<WorkflowLogSettingsModel> UpdateSettingsAsync(
        bool isEnabled,
        string audience,
        CancellationToken cancellationToken = default);

    Task<bool> DeleteAsync(int id, CancellationToken cancellationToken = default);

    Task<int> DeleteRangeAsync(
        DateTimeOffset fromUtc,
        DateTimeOffset toUtc,
        CancellationToken cancellationToken = default);

    Task<int> DeleteAllAsync(CancellationToken cancellationToken = default);
}

public sealed class WorkflowLogService(
    AppDbContext db,
    IRealtimeNotifier realtimeNotifier,
    IHttpContextAccessor? httpContextAccessor = null,
    TimeProvider? timeProvider = null) : IWorkflowLogService
{
    public Task<WorkflowLogEntryModel> LogAsync(
        ClaimsPrincipal user,
        string action,
        CancellationToken cancellationToken = default)
        => LogAsync(user, action, GetRequestLaunchMode(), cancellationToken);

    public Task<WorkflowLogEntryModel> LogAsync(
        ClaimsPrincipal user,
        string action,
        string? launchMode,
        CancellationToken cancellationToken)
    {
        var role = user.FindFirstValue(ClaimTypes.Role) ?? string.Empty;
        var actorName = user.FindFirstValue("display_name") ?? user.Identity?.Name ?? GetFallbackActorName(role);
        var actorEmployeeId = int.TryParse(user.FindFirstValue("employee_id"), out var employeeId) ? employeeId : (int?)null;

        return PersistAsync(role, actorName, actorEmployeeId, action, launchMode, cancellationToken);
    }

    public Task<WorkflowLogEntryModel> LogAsync(
        string actorRole,
        string actorName,
        int? actorEmployeeId,
        string action,
        CancellationToken cancellationToken = default)
        => PersistAsync(actorRole, actorName, actorEmployeeId, action, GetRequestLaunchMode(), cancellationToken);

    private string? GetRequestLaunchMode()
        => httpContextAccessor?.HttpContext?.Request.Headers["X-GF-Launch-Mode"].ToString();

    private async Task<WorkflowLogEntryModel> PersistAsync(
        string actorRole,
        string actorName,
        int? actorEmployeeId,
        string action,
        string? launchMode,
        CancellationToken cancellationToken)
    {
        var normalizedRole = NormalizeActorRole(actorRole);
        var entry = new WorkflowLogEntryModel
        {
            OccurredAtUtc = DateTimeOffset.UtcNow,
            ActorRole = normalizedRole,
            ActorEmployeeId = actorEmployeeId,
            ActorName = string.IsNullOrWhiteSpace(actorName) ? GetFallbackActorName(actorRole) : actorName.Trim(),
            Action = action.Trim(),
            LaunchMode = launchMode is "pwa" or "browser" ? launchMode : null,
        };

        var settings = await GetSettingsAsync(cancellationToken).ConfigureAwait(false);
        if (!ShouldPersist(settings, normalizedRole))
        {
            return entry;
        }

        db.WorkflowLogEntries.Add(entry);
        await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
        await realtimeNotifier.NotifyWorkflowLogCreatedAsync(entry).ConfigureAwait(false);
        return entry;
    }

    public async Task<IReadOnlyList<WorkflowLogEntryModel>> GetRecentAsync(CancellationToken cancellationToken = default)
    {
        var entries = await db.WorkflowLogEntries
            .AsNoTracking()
            .ToListAsync(cancellationToken)
            .ConfigureAwait(false);

        return entries
            .OrderByDescending(entry => entry.OccurredAtUtc)
            .ToList();
    }

    public async Task<WorkflowLogSettingsModel> GetSettingsAsync(CancellationToken cancellationToken = default)
        => await db.WorkflowLogSettings
            .AsNoTracking()
            .SingleOrDefaultAsync(settings => settings.Id == WorkflowLogSettingsModel.SingletonId, cancellationToken)
            .ConfigureAwait(false)
            ?? new WorkflowLogSettingsModel();

    public async Task<WorkflowLogSettingsModel> UpdateSettingsAsync(
        bool isEnabled,
        string audience,
        CancellationToken cancellationToken = default)
    {
        var normalizedAudience = NormalizeAudience(audience);
        var settings = await db.WorkflowLogSettings
            .SingleOrDefaultAsync(item => item.Id == WorkflowLogSettingsModel.SingletonId, cancellationToken)
            .ConfigureAwait(false);

        // No policy row means visits and foreground activity could not be collected.
        // Recreating it is a coverage change even when its values equal the defaults.
        var changed = settings is null || settings.IsEnabled != isEnabled || settings.Audience != normalizedAudience;
        if (settings is null)
        {
            settings = new WorkflowLogSettingsModel();
            db.WorkflowLogSettings.Add(settings);
        }
        settings.IsEnabled = isEnabled;
        settings.Audience = normalizedAudience;
        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
        if (changed)
        {
            await ScheduleModificationAudit.InvalidateCoverageAsync(db, (timeProvider ?? TimeProvider.System).GetUtcNow().ToUnixTimeSeconds(),
                isEnabled && normalizedAudience == WorkflowLogSettingsModel.AllAudience, cancellationToken);
            // Do not stitch observations across a logging-policy change, even if it is undone quickly.
            var cutoff = (timeProvider ?? TimeProvider.System).GetUtcNow().ToUnixTimeSeconds() - WorkflowAnalyticsService.MaximumGapSeconds;
            await db.ForegroundActivitySessions.Where(session => !session.IsClosed && session.LastUnix >= cutoff)
                .ExecuteUpdateAsync(setters => setters.SetProperty(session => session.IsClosed, true), cancellationToken)
                .ConfigureAwait(false);
        }
        await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
        await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);
        return settings;
    }

    public async Task<bool> DeleteAsync(int id, CancellationToken cancellationToken = default)
    {
        if (id <= 0)
        {
            return false;
        }

        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken);
        var deleted = await db.WorkflowLogEntries.Where(entry => entry.Id == id).ExecuteDeleteAsync(cancellationToken);
        if (deleted > 0) await ScheduleModificationAudit.InvalidateCoverageAsync(db, (timeProvider ?? TimeProvider.System).GetUtcNow().ToUnixTimeSeconds(), null, cancellationToken);
        await transaction.CommitAsync(cancellationToken);
        return deleted > 0;
    }

    public async Task<int> DeleteRangeAsync(
        DateTimeOffset fromUtc,
        DateTimeOffset toUtc,
        CancellationToken cancellationToken = default)
    {
        if (toUtc <= fromUtc)
        {
            throw new ArgumentException("The end of the workflow-log range must be after its start.", nameof(toUtc));
        }

        // A session touching a deleted interval cannot continue to contribute an inferred duration.
        var fromUnix = fromUtc.ToUnixTimeSeconds();
        var toUnix = toUtc.ToUnixTimeSeconds() + (toUtc.Ticks % TimeSpan.TicksPerSecond == 0 ? 0 : 1);
        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
        await db.ForegroundActivitySessions
            .Where(session => session.StartedUnix < toUnix && session.LastUnix >= fromUnix)
            .ExecuteDeleteAsync(cancellationToken).ConfigureAwait(false);
        var eventFrom = fromUnix + (fromUtc.Ticks % TimeSpan.TicksPerSecond == 0 ? 0 : 1);
        var deletedEvents = await db.ScheduleModificationEvents.Where(e => e.OccurredUnix >= eventFrom && e.OccurredUnix < toUnix).ExecuteDeleteAsync(cancellationToken);
        await ScheduleModificationAudit.InvalidateCoverageAsync(db, Math.Min(toUnix, (timeProvider ?? TimeProvider.System).GetUtcNow().ToUnixTimeSeconds()), null, cancellationToken, purgeProofs: deletedEvents > 0);
        var count = await db.Database.ExecuteSqlInterpolatedAsync(
            $"DELETE FROM workflow_log_entry WHERE occurred_at_utc >= {fromUtc.ToUniversalTime()} AND occurred_at_utc < {toUtc.ToUniversalTime()}",
            cancellationToken).ConfigureAwait(false);
        await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);
        return count;
    }

    public async Task<int> DeleteAllAsync(CancellationToken cancellationToken = default)
    {
        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
        await db.ForegroundActivitySessions.ExecuteDeleteAsync(cancellationToken).ConfigureAwait(false);
        var deletedEvents = await db.ScheduleModificationEvents.ExecuteDeleteAsync(cancellationToken);
        await ScheduleModificationAudit.InvalidateCoverageAsync(db, (timeProvider ?? TimeProvider.System).GetUtcNow().ToUnixTimeSeconds(), null, cancellationToken, purgeProofs: deletedEvents > 0);
        var count = await db.WorkflowLogEntries.ExecuteDeleteAsync(cancellationToken).ConfigureAwait(false);
        await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);
        return count;
    }

    private static bool ShouldPersist(WorkflowLogSettingsModel settings, string actorRole)
    {
        if (!settings.IsEnabled)
        {
            return false;
        }

        return settings.Audience switch
        {
            WorkflowLogSettingsModel.ManagersAudience => actorRole == AuthRoles.Manager,
            WorkflowLogSettingsModel.EmployeesAudience => actorRole == AuthRoles.Employee,
            _ => true,
        };
    }

    private static string NormalizeAudience(string audience)
    {
        var normalized = audience.Trim().ToLowerInvariant();
        return normalized switch
        {
            WorkflowLogSettingsModel.AllAudience => normalized,
            WorkflowLogSettingsModel.ManagersAudience => normalized,
            WorkflowLogSettingsModel.EmployeesAudience => normalized,
            _ => throw new ArgumentException("Audience must be all, managers, or employees.", nameof(audience)),
        };
    }

    private static string NormalizeActorRole(string actorRole)
        => actorRole.Trim().ToLowerInvariant() switch
        {
            AuthRoles.Employee => AuthRoles.Employee,
            "system" => "system",
            _ => AuthRoles.Manager,
        };

    private static string GetFallbackActorName(string? actorRole)
        => string.Equals(actorRole, AuthRoles.Employee, StringComparison.OrdinalIgnoreCase)
            ? "Employee"
            : "Manager";
}
