using System.Security.Claims;
using BusinessLogicLayer.Services.Abstractions;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.SignalR;
using WebApi.Auth;
using WebApi.Contracts.WorkflowLogs;
using WebApi.Services;

namespace WebApi.Realtime;

public interface IEmployeePresenceClient
{
    Task PresenceChanged(EmployeePresenceChangedMessage message);

    Task ScheduleChanged(ScheduleChangedMessage message);

    Task ManagerDataChanged(ManagerDataChangedMessage message);

    Task ShiftSwapsChanged(ShiftSwapsChangedMessage message);

    Task WorkflowLogCreated(WorkflowLogDto message);

    Task ScheduleEditLockChanged(ScheduleEditLockChangedMessage message);

    Task ManagerEditLockChanged(ManagerEditLockChangedMessage message);

    Task SessionRevoked(EmployeeSessionRevokedMessage message)
        => Task.CompletedTask;
}

public sealed class EmployeeSessionRevokedMessage
{
    public int EmployeeId { get; init; }

    public DateTimeOffset RevokedAtUtc { get; init; }
}

public sealed class EmployeePresenceChangedMessage
{
    public int EmployeeId { get; init; }

    public bool IsOnline { get; init; }

    public DateTimeOffset ChangedAtUtc { get; init; }

    public DateTimeOffset? LastLoginAtUtc { get; init; }
}

public sealed class ScheduleChangedMessage
{
    public int ContainerId { get; init; }

    public int GraphId { get; init; }

    public string Reason { get; init; } = string.Empty;

    public DateTimeOffset ChangedAtUtc { get; init; }
}

public sealed class ManagerDataChangedMessage
{
    public string ResourceType { get; init; } = string.Empty;

    public string? ResourceId { get; init; }

    public int? ContainerId { get; init; }

    public int? GraphId { get; init; }

    public string Reason { get; init; } = string.Empty;

    public DateTimeOffset ChangedAtUtc { get; init; }
}

public sealed class ShiftSwapsChangedMessage
{
    public int? ContainerId { get; init; }

    public int? GraphId { get; init; }

    public int? ScheduleId { get; init; }

    public int? ShiftSwapId { get; init; }

    public string Reason { get; init; } = string.Empty;

    public DateTimeOffset ChangedAtUtc { get; init; }
}

public sealed class ScheduleEditLockChangedMessage
{
    public int ContainerId { get; init; }

    public int GraphId { get; init; }

    public bool IsLocked { get; init; }

    public string? LockedBy { get; init; }

    public int? LockedByManagerId { get; init; }

    public DateTimeOffset ChangedAtUtc { get; init; }
}

public sealed class ManagerEditLockChangedMessage
{
    public string ResourceType { get; init; } = string.Empty;

    public string ResourceId { get; init; } = string.Empty;

    public int? ContainerId { get; init; }

    public int? GraphId { get; init; }

    public bool IsLocked { get; init; }

    public string? LockedBy { get; init; }

    public int? LockedByManagerId { get; init; }

    public DateTimeOffset ChangedAtUtc { get; init; }

    public long Sequence { get; init; }
}

/// <summary>
/// Shared realtime hub used for precise employee presence and future notification fan-out.
/// Employees connect once per browser session; managers subscribe to presence updates for live UI.
/// </summary>
[Authorize]
public sealed class EmployeePresenceHub : Hub<IEmployeePresenceClient>
{
    public const string RoutePattern = "/api/realtime/presence";

    public const string ManagersGroupName = "presence:managers";
    public const string SystemManagersGroupName = "presence:system-managers";
    private readonly IEmployeePresenceService _employeePresenceService;
    private readonly IManagerPresenceService _managerPresenceService;
    private readonly IEmployeeAccountService _employeeAccountService;
    private readonly IManagerEditLockService _managerEditLockService;
    private readonly IRealtimeNotifier _realtimeNotifier;
    private readonly IWorkflowLogService _workflowLogService;
    private readonly ILogger<EmployeePresenceHub> _logger;
    private readonly WorkflowAnalyticsService? _analytics;

    public EmployeePresenceHub(
        IEmployeePresenceService employeePresenceService,
        IManagerPresenceService managerPresenceService,
        IEmployeeAccountService employeeAccountService,
        IManagerEditLockService managerEditLockService,
        IRealtimeNotifier realtimeNotifier,
        IWorkflowLogService workflowLogService,
        ILogger<EmployeePresenceHub> logger,
        WorkflowAnalyticsService? analytics = null)
    {
        _employeePresenceService = employeePresenceService;
        _managerPresenceService = managerPresenceService;
        _employeeAccountService = employeeAccountService;
        _managerEditLockService = managerEditLockService;
        _realtimeNotifier = realtimeNotifier;
        _workflowLogService = workflowLogService;
        _logger = logger;
        _analytics = analytics;
    }

    public Task RecordAppVisit()
        => _analytics?.RecordVisitAsync(Context.User,
            Context.GetHttpContext()?.Request.Query["launchMode"].ToString(), Context.ConnectionAborted)
           ?? Task.CompletedTask;

    public Task RecordForegroundActivity()
        => _analytics?.RecordForegroundAsync(Context.User, Context.ConnectionAborted) ?? Task.CompletedTask;

    public async Task<IReadOnlyList<ManagerEditLockState>> SetManagerEditLocks(IReadOnlyList<ManagerEditLockTarget> locks)
    {
        if (!string.Equals(Context.User?.FindFirstValue(ClaimTypes.Role), AuthRoles.Manager, StringComparison.Ordinal))
        {
            throw new HubException("Only managers can lock records for editing.");
        }

        var lockedBy = Context.User?.FindFirstValue("display_name") ?? Context.User?.Identity?.Name ?? "Manager";
        RequirePcMode();
        var managerId = TryGetManagerId(Context.User);
        var result = _managerEditLockService.SetLocks(Context.ConnectionId, managerId, lockedBy, locks);
        foreach (var change in result.ChangedStates)
        {
            await _realtimeNotifier.NotifyManagerEditLockChangedAsync(change).ConfigureAwait(false);
        }

        return result.RequestedStates;
    }

    public ScheduleEditLockSnapshot GetActiveScheduleEditLocks()
    {
        if (!string.Equals(Context.User?.FindFirstValue(ClaimTypes.Role), AuthRoles.Manager, StringComparison.Ordinal))
        {
            throw new HubException("Only managers can observe schedules being edited.");
        }

        RequirePcMode();
        return _managerEditLockService.GetScheduleLockSnapshot();
    }

    public async Task<IReadOnlyList<ScheduleEditLockState>> SetScheduleEditLocks(IReadOnlyList<ScheduleEditLockTarget> locks)
    {
        RequirePcMode();
        var states = await SetManagerEditLocks(locks
            .Select(target => ManagerEditLockTargets.Schedule(target.ContainerId, target.GraphId))
            .ToList()).ConfigureAwait(false);

        return states
            .Where(state => state.ResourceType == ManagerEditResourceTypes.Schedule &&
                            state.ContainerId is > 0 &&
                            state.GraphId is > 0)
            .Select(state => new ScheduleEditLockState(
                state.ContainerId!.Value,
                state.GraphId!.Value,
                state.IsLocked,
                state.LockedBy,
                state.ChangedAtUtc,
                state.LockedByManagerId))
            .ToList();
    }

    public override async Task OnConnectedAsync()
    {
        if (Context.User?.Identity?.IsAuthenticated != true)
        {
            await base.OnConnectedAsync().ConfigureAwait(false);
            return;
        }

        if (string.Equals(Context.User.FindFirstValue(ClaimTypes.Role), AuthRoles.Manager, StringComparison.Ordinal))
        {
            var mode = Context.User.FindFirstValue(ManagerWorkspaceModes.ClaimType) ?? ManagerWorkspaceModes.Pc;
            if (mode is not (ManagerWorkspaceModes.Pc or ManagerWorkspaceModes.Phone))
            {
                Context.Abort();
                return;
            }
            if (mode == ManagerWorkspaceModes.Pc)
            {
                await Groups.AddToGroupAsync(Context.ConnectionId, ManagersGroupName).ConfigureAwait(false);
                if (Context.User.HasClaim(AuthPolicies.SystemManagerClaim, "true"))
                {
                    await Groups.AddToGroupAsync(Context.ConnectionId, SystemManagersGroupName).ConfigureAwait(false);
                }
            }

            var managerId = TryGetManagerId(Context.User);
            if (managerId is > 0)
            {
                var change = _managerPresenceService.ConnectManager(managerId.Value, Context.ConnectionId, DateTimeOffset.UtcNow);
                if (change.StateChanged)
                {
                    await NotifyManagerPresenceChangedAsync(change.ManagerId).ConfigureAwait(false);
                }
            }
        }

        if (TryGetEmployeeId(Context.User, out var employeeId))
        {
            await Groups.AddToGroupAsync(Context.ConnectionId, GetEmployeeGroupName(employeeId)).ConfigureAwait(false);

            var nowUtc = DateTimeOffset.UtcNow;
            var change = _employeePresenceService.ConnectEmployee(employeeId, Context.ConnectionId, nowUtc);

            DateTimeOffset? lastLoginAtUtc = null;
            try
            {
                await _employeeAccountService.TouchLastSeenAsync(employeeId, Context.ConnectionAborted).ConfigureAwait(false);
                lastLoginAtUtc = (await _employeeAccountService
                    .GetByEmployeeIdAsync(employeeId, Context.ConnectionAborted)
                    .ConfigureAwait(false))?.LastLoginAtUtc;
            }
            catch (Exception ex)
            {
                _logger.LogDebug(ex, "Employee presence DB touch skipped for employee {EmployeeId}.", employeeId);
            }

            if (change.StateChanged)
            {
                try
                {
                    var launchMode = Context.GetHttpContext()?.Request.Query["launchMode"].ToString();
                    await _workflowLogService.LogAsync(Context.User!, "Online", launchMode, CancellationToken.None).ConfigureAwait(false);
                }
                catch (Exception ex)
                {
                    _logger.LogDebug(ex, "Employee online workflow log failed for employee {EmployeeId}.", employeeId);
                }

                await BroadcastPresenceChangedAsync(change, lastLoginAtUtc).ConfigureAwait(false);
            }
        }

        await base.OnConnectedAsync().ConfigureAwait(false);
    }

    public override async Task OnDisconnectedAsync(Exception? exception)
    {
        var lockChanges = _managerEditLockService.ReleaseConnection(Context.ConnectionId);
        foreach (var lockChange in lockChanges)
        {
            await _realtimeNotifier.NotifyManagerEditLockChangedAsync(lockChange).ConfigureAwait(false);
        }

        var managerChange = _managerPresenceService.DisconnectConnection(Context.ConnectionId, DateTimeOffset.UtcNow);
        if (managerChange is not null && managerChange.StateChanged)
        {
            await NotifyManagerPresenceChangedAsync(managerChange.ManagerId).ConfigureAwait(false);
        }

        var change = _employeePresenceService.DisconnectConnection(Context.ConnectionId, DateTimeOffset.UtcNow);
        if (change is not null)
        {
            try
            {
                await _employeeAccountService.TouchLastSeenAsync(change.EmployeeId, CancellationToken.None).ConfigureAwait(false);
            }
            catch (Exception ex)
            {
                _logger.LogDebug(ex, "Employee presence disconnect touch skipped for employee {EmployeeId}.", change.EmployeeId);
            }

            if (change.StateChanged)
            {
                await BroadcastPresenceChangedAsync(change).ConfigureAwait(false);
            }
        }

        await base.OnDisconnectedAsync(exception).ConfigureAwait(false);
    }

    private bool IsPcMode() => (Context.User?.FindFirstValue(ManagerWorkspaceModes.ClaimType) ?? ManagerWorkspaceModes.Pc) == ManagerWorkspaceModes.Pc;

    private void RequirePcMode()
    {
        if (!IsPcMode()) throw new HubException("Manager PC mode is required to edit locks.");
    }

    private Task BroadcastPresenceChangedAsync(EmployeePresenceChange change, DateTimeOffset? lastLoginAtUtc = null)
        => Clients.Group(ManagersGroupName).PresenceChanged(new EmployeePresenceChangedMessage
        {
            EmployeeId = change.EmployeeId,
            IsOnline = change.IsOnline,
            ChangedAtUtc = change.OccurredAtUtc,
            LastLoginAtUtc = lastLoginAtUtc,
        });

    private Task NotifyManagerPresenceChangedAsync(int managerId)
        => _realtimeNotifier.NotifyManagerDataChangedAsync(
            ManagerEditResourceTypes.ManagerProfile,
            managerId.ToString(),
            "manager-presence-changed");

    private static bool TryGetEmployeeId(ClaimsPrincipal user, out int employeeId)
    {
        employeeId = 0;

        if (!string.Equals(user.FindFirstValue(ClaimTypes.Role), AuthRoles.Employee, StringComparison.Ordinal))
        {
            return false;
        }

        return int.TryParse(user.FindFirstValue("employee_id"), out employeeId) && employeeId > 0;
    }

    internal static string GetEmployeeGroupName(int employeeId)
        => $"presence:employee:{employeeId}";

    private static int? TryGetManagerId(ClaimsPrincipal? user)
        => int.TryParse(user?.FindFirstValue("manager_id"), out var managerId) && managerId > 0
            ? managerId
            : null;
}
