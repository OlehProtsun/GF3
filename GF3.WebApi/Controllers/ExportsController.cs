using BusinessLogicLayer.Services.Abstractions;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using WebApi.Auth;
using WebApi.Infrastructure;
using WebApi.Services;

namespace WebApi.Controllers;

[ApiController]
[Route("api")]
[Authorize(Roles = AuthRoles.Manager)]
/// <summary>
/// Exposes graph and container export endpoints.
/// Export generation lives in business services; the controller only selects the correct
/// content type and file name for the HTTP response.
/// </summary>
public sealed class ExportsController : ControllerBase
{
    private const string ExcelContentType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
    private const string SqlContentType = "text/plain; charset=utf-8";

    private readonly IGraphExportService _graphExportService;
    private readonly IGraphTemplateExportService _graphTemplateExportService;

    public ExportsController(IGraphExportService graphExportService, IGraphTemplateExportService graphTemplateExportService)
    {
        _graphExportService = graphExportService;
        _graphTemplateExportService = graphTemplateExportService;
    }

    [HttpGet("containers/{containerId:int}/graphs/{graphId:int}/export/excel")]
    [Produces("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")]
    public async Task<IActionResult> ExportExcel(int containerId, int graphId, [FromQuery] bool includeStyles = true, [FromQuery] bool includeEmployees = true, CancellationToken cancellationToken = default)
    {
        var (bytes, fileName) = await _graphTemplateExportService
            .ExportGraphToXlsxAsync(containerId, graphId, includeStyles, includeEmployees, cancellationToken)
            .ConfigureAwait(false);

        return File(bytes, ExcelContentType, fileName);
    }

    [HttpGet("containers/{containerId:int}/graphs/{graphId:int}/export/sql")]
    [Produces("text/plain")]
    public async Task<IActionResult> ExportGraphSql(int containerId, int graphId, [FromQuery] bool includeStyles = true, [FromQuery] bool includeEmployees = true, CancellationToken cancellationToken = default)
    {
        var bytes = await _graphExportService
            .ExportGraphSqlAsync(containerId, graphId, includeEmployees, includeStyles, cancellationToken)
            .ConfigureAwait(false);

        var fileName = $"GF3_Graph_{graphId}_{DateTime.UtcNow:yyyyMMdd_HHmm}.sql";
        return File(bytes, SqlContentType, fileName);
    }

    [HttpGet("containers/{containerId:int}/graphs/{graphId:int}/export/pdf")]
    [Produces("application/pdf")]
    public async Task<IActionResult> ExportPdf(
        int containerId,
        int graphId,
        [FromServices] IScheduleWorksheetPdfRenderer renderer,
        [FromServices] TimeProvider timeProvider,
        [FromServices] ILogger<ExportsController> logger,
        CancellationToken cancellationToken)
    {
        Response.Headers.CacheControl = "private, no-store";
        try
        {
            var (workbook, fileName) = await _graphTemplateExportService
                .ExportGraphToXlsxAsync(containerId, graphId, true, true, cancellationToken)
                .ConfigureAwait(false);
            var pdf = renderer.Render(workbook, timeProvider.GetUtcNow(), cancellationToken);
            return File(pdf, "application/pdf", Path.ChangeExtension(fileName, ".pdf"));
        }
        catch (Exception exception) when (exception is not KeyNotFoundException
            and not OperationCanceledException and not BadHttpRequestException
            and not BusinessLogicLayer.Common.ValidationException
            and not System.ComponentModel.DataAnnotations.ValidationException
            and not UnauthorizedAccessException)
        {
            logger.LogError(exception, "PDF generation failed for graph {GraphId} in container {ContainerId}", graphId, containerId);
            var problem = ApiProblemDetailsFactory.CreateProblem(HttpContext, StatusCodes.Status500InternalServerError,
                "PDF generation failed", "Could not export this schedule to PDF.", "pdf_generation_error");
            return new ObjectResult(problem) { StatusCode = problem.Status, ContentTypes = { "application/problem+json" } };
        }
    }

    [HttpGet("containers/{containerId:int}/export/excel")]
    [Produces("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")]
    public async Task<IActionResult> ExportContainerExcel(int containerId, [FromQuery] bool includeStyles = true, [FromQuery] bool includeEmployees = true, CancellationToken cancellationToken = default)
    {
        var (bytes, fileName) = await _graphTemplateExportService
            .ExportContainerToXlsxAsync(containerId, includeStyles, includeEmployees, cancellationToken)
            .ConfigureAwait(false);

        return File(bytes, ExcelContentType, fileName);
    }

    [HttpGet("containers/{containerId:int}/export/sql")]
    [Produces("text/plain")]
    public async Task<IActionResult> ExportContainerSql(int containerId, [FromQuery] bool includeStyles = true, [FromQuery] bool includeEmployees = true, CancellationToken cancellationToken = default)
    {
        var bytes = await _graphExportService
            .ExportContainerSqlAsync(containerId, includeEmployees, includeStyles, cancellationToken)
            .ConfigureAwait(false);

        var fileName = $"GF3_Container_{containerId}_{DateTime.UtcNow:yyyyMMdd_HHmm}.sql";
        return File(bytes, SqlContentType, fileName);
    }
}
