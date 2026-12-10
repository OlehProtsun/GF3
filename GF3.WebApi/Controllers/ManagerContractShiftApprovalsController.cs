using System.Security.Claims;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using WebApi.Auth;
using WebApi.Contracts.ShiftSwaps;
using WebApi.Realtime;
using WebApi.ShiftSwaps;

namespace WebApi.Controllers;

[ApiController, Route("api/containers/{containerId:int}/graphs/{graphId:int}/shift-swap-approvals"), Authorize(Roles = AuthRoles.Manager)]
public sealed class ManagerContractShiftApprovalsController(
    ContractShiftApprovalService service, IManagerEditLockService locks, IRealtimeNotifier notifier) : ControllerBase
{
    private int ManagerId => int.TryParse(User.FindFirstValue("manager_id"), out var id) && id > 0
        ? id : throw new BadHttpRequestException("The current manager session is invalid.");
    [HttpGet]
    public async Task<ActionResult<IReadOnlyList<ContractShiftApprovalDto>>> Get(int containerId, int graphId, CancellationToken ct)
        => Ok(await service.GetGraphRequestsAsync(containerId, graphId, ct));

    [HttpGet("{id:int}")]
    [ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
    public async Task<ActionResult<ContractShiftApprovalDto>> GetGraphRequest(int containerId, int graphId, int id, CancellationToken ct)
        => Ok(await service.GetGraphRequestAsync(containerId, graphId, id, ct));

    [HttpPost("{id:int}/approve")]
    public async Task<ActionResult<ContractShiftApprovalDto>> Approve(int containerId, int graphId, int id, CancellationToken ct)
        => await ReviewAsync(containerId, graphId, id, approve: true, ct);

    [HttpPost("{id:int}/reject")]
    public async Task<ActionResult<ContractShiftApprovalDto>> Reject(int containerId, int graphId, int id, CancellationToken ct)
        => await ReviewAsync(containerId, graphId, id, approve: false, ct);

    private async Task<ActionResult<ContractShiftApprovalDto>> ReviewAsync(
        int containerId, int graphId, int id, bool approve, CancellationToken ct)
    {
        var managerId = ManagerId;
        try
        {
            var targets = await service.GetReviewTargetsAsync(containerId, graphId, id, ct);
            return await ManagerEditLockHttp.WithReviewLocksAsync<ContractShiftApprovalDto>(
                this, locks, notifier, managerId, targets, async () => Ok(approve
                    ? await service.ApproveAsync(managerId, containerId, graphId, id, HttpContext, ct, targets)
                    : await service.RejectAsync(managerId, containerId, graphId, id, HttpContext, ct, targets)));
        }
        catch (Exception exception) when (ShiftSwapRules.IsSqliteWriterConflict(exception))
        {
            throw new ContractShiftConflictException("CONTRACT_CONCURRENT_CHANGE",
                "This request changed during another operation. Refresh and try again.");
        }
    }
}
