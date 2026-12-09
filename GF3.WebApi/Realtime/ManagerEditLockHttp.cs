using System.Security.Claims;
using Microsoft.AspNetCore.Mvc;

namespace WebApi.Realtime;

public static class ManagerEditLockHttp
{
    private static readonly TimeSpan ReviewLockNotificationTimeout = TimeSpan.FromSeconds(8);

    public static ActionResult? CreateConflictResult(
        ControllerBase controller,
        IManagerEditLockService? editLockService,
        ManagerEditLockTarget target,
        string resourceLabel)
    {
        if (editLockService is null)
        {
            return null;
        }

        var state = editLockService.GetLockState(target);
        if (state?.IsLocked != true || IsCurrentManagerOwner(controller.User, state))
        {
            return null;
        }

        return CreateConflictResult(controller, state, resourceLabel);
    }

    internal static async Task<ActionResult<T>> WithReviewLocksAsync<T>(
        ControllerBase controller,
        IManagerEditLockService locks,
        IRealtimeNotifier notifier,
        int managerId,
        IReadOnlyList<ManagerEditLockTarget> targets,
        Func<Task<ActionResult<T>>> review)
    {
        var requestAborted = controller.HttpContext.RequestAborted;
        requestAborted.ThrowIfCancellationRequested();

        var holderId = $"review:{Guid.NewGuid():N}";
        var displayName = controller.User.FindFirstValue("display_name") ?? controller.User.Identity?.Name ?? "Manager";
        if (locks.TryAcquireReview(holderId, managerId, displayName, targets, out var changes) is { } conflict)
        {
            return CreateConflictResult(controller, conflict, "This schedule");
        }

        try
        {
            await PublishAsync(changes, requestAborted).ConfigureAwait(false);
            requestAborted.ThrowIfCancellationRequested();
            return await review().ConfigureAwait(false);
        }
        finally
        {
            var released = locks.ReleaseConnection(holderId);
            await PublishAsync(released, CancellationToken.None).ConfigureAwait(false);
        }

        Task PublishAsync(IReadOnlyList<ManagerEditLockState> states, CancellationToken cancellationToken)
            => Task.WhenAll(states.Select(state => PublishStateAsync(state, cancellationToken)));

        async Task PublishStateAsync(ManagerEditLockState state, CancellationToken cancellationToken)
        {
            try
            {
                await notifier.NotifyManagerEditLockChangedAsync(state)
                    .WaitAsync(ReviewLockNotificationTimeout, cancellationToken).ConfigureAwait(false);
            }
            catch (Exception exception) when (!cancellationToken.IsCancellationRequested)
            {
                controller.HttpContext.RequestServices?.GetService<ILogger<ManagerEditLockService>>()?
                    .LogWarning(exception, "Could not publish schedule review lock for graph {GraphId}.", state.GraphId);
            }
        }
    }

    private static ActionResult CreateConflictResult(
        ControllerBase controller, ManagerEditLockState state, string resourceLabel)
    {
        var lockedBy = string.IsNullOrWhiteSpace(state.LockedBy) ? "another manager" : state.LockedBy;
        return controller.Conflict(new ProblemDetails
        {
            Type = "edit_lock_conflict",
            Title = "Edit Locked",
            Status = StatusCodes.Status409Conflict,
            Detail = $"{resourceLabel} is currently being edited by {lockedBy}.",
            Instance = controller.HttpContext.Request.Path,
        });
    }

    private static bool IsCurrentManagerOwner(ClaimsPrincipal user, ManagerEditLockState state)
    {
        if (!state.LockedByManagerId.HasValue)
        {
            return false;
        }

        return int.TryParse(user.FindFirstValue("manager_id"), out var managerId) &&
               managerId == state.LockedByManagerId.Value;
    }
}
