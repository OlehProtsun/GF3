using System.ComponentModel.DataAnnotations;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using WebApi.Auth;
using WebApi.Contracts.WorkflowLogs;
using WebApi.Services;

namespace WebApi.Controllers;

[ApiController]
[Route("api/workflow-logs/analytics")]
[Authorize(Policy = AuthPolicies.SystemManager)]
[ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
public sealed class WorkflowAnalyticsController(WorkflowAnalyticsService analytics) : ControllerBase
{
    [HttpGet]
    [ProducesResponseType<WorkflowAnalyticsDto>(StatusCodes.Status200OK)]
    public async Task<ActionResult<WorkflowAnalyticsDto>> Get(CancellationToken cancellationToken,
        [FromQuery, RegularExpression("^(day|week|month|all)$")] string period = "week")
        => Ok(await analytics.ReadAsync(period, cancellationToken));
}
