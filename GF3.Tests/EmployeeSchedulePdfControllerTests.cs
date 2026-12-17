using System.Security.Claims;
using BusinessLogicLayer.Services.Abstractions;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging.Abstractions;
using WebApi.Auth;
using WebApi.Controllers;
using WebApi.Services;

namespace GF3.Tests;

public sealed class EmployeeSchedulePdfControllerTests
{
    private static readonly DateTimeOffset GeneratedAtUtc = new(2026, 12, 11, 14, 32, 0, TimeSpan.Zero);
    [Fact]
    public async Task GetPdf_ReturnsAuthorizedAttachmentWithNoStore()
    {
        var exporter = new Exporter();
        var renderer = new Renderer();
        var controller = Create(exporter, renderer);
        var result = Assert.IsType<FileContentResult>(await controller.GetPdf(33, default));
        Assert.Equal("application/pdf", result.ContentType);
        Assert.StartsWith("GF3_Graph_33_", result.FileDownloadName);
        Assert.EndsWith(".pdf", result.FileDownloadName);
        Assert.Equal(renderer.Bytes, result.FileContents);
        Assert.Equal((7, 33), exporter.Request);
        Assert.Equal(GeneratedAtUtc, renderer.GeneratedAtUtc);
        Assert.Equal("private, no-store", controller.Response.Headers.CacheControl.ToString());
    }

    [Theory]
    [InlineData(null)]
    [InlineData("0")]
    [InlineData("invalid")]
    public async Task GetPdf_RejectsInvalidSession(string? claim)
        => await Assert.ThrowsAsync<BadHttpRequestException>(() => Create(new(), new(), claim).GetPdf(33, default));

    [Fact]
    public async Task GetPdf_PreservesNotFoundValidationAndCancellation()
    {
        foreach (var error in new Exception[] { new KeyNotFoundException("Schedule was not found."),
            new OperationCanceledException(), BusinessLogicLayer.Common.ValidationException.ForField("graphId", "Invalid") })
        {
            var controller = Create(new Exporter { Error = error }, new());
            var actual = await Record.ExceptionAsync(() => controller.GetPdf(33, default));
            Assert.Same(error, actual);
        }
        var rendererError = new OperationCanceledException();
        Assert.Same(rendererError, await Record.ExceptionAsync(() => Create(new(), new Renderer { Error = rendererError }).GetPdf(33, default)));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task GetPdf_SanitizesExporterAndRendererFailures(bool exportFailure)
    {
        var error = new InvalidOperationException("private template path and data");
        var result = Assert.IsType<ObjectResult>(await Create(new Exporter { Error = exportFailure ? error : null },
            new Renderer { Error = exportFailure ? null : error }).GetPdf(33, default));
        Assert.Equal(500, result.StatusCode);
        var problem = Assert.IsType<ProblemDetails>(result.Value);
        Assert.Equal("pdf_generation_error", problem.Type);
        Assert.DoesNotContain("private", problem.Detail);
        Assert.Contains("application/problem+json", result.ContentTypes);
    }

    [Fact]
    public void Roles_KeepEmployeeAndManagerExportsSeparate()
    {
        Assert.Equal(AuthRoles.Employee, typeof(EmployeeSchedulePdfController).GetCustomAttributes(typeof(AuthorizeAttribute), true)
            .Cast<AuthorizeAttribute>().Single().Roles);
        Assert.Equal(AuthRoles.Manager, typeof(ExportsController).GetCustomAttributes(typeof(AuthorizeAttribute), true)
            .Cast<AuthorizeAttribute>().Single().Roles);
    }

    [Theory]
    [InlineData("ok")]
    [InlineData("export")]
    [InlineData("render")]
    public async Task GetPublicPdf_AllowsNonmembersOfPublishedSchedulesAndUsesPreviewExport(string scenario)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var fixture = await EmployeePublicSchedulesTests.Seed(db);
        var failure = new InvalidOperationException("private fixture template detail");
        var exporter = new Exporter { Error = scenario == "export" ? failure : null };
        var renderer = new Renderer { Error = scenario == "render" ? failure : null };
        var controller = Create(exporter, renderer, fixture.Owner.ToString());
        foreach (var denied in fixture.Hidden)
            Assert.IsType<NotFoundResult>(await controller.GetPublicPdf(denied, db, default));
        Assert.IsType<NotFoundResult>(await Create(exporter, renderer, int.MaxValue.ToString()).GetPublicPdf(fixture.Preview, db, default));
        Assert.Null(exporter.PreviewRequest);
        var result = await controller.GetPublicPdf(fixture.Preview, db, default);
        Assert.Equal((fixture.Container, fixture.Preview), exporter.PreviewRequest);
        Assert.Equal("private, no-store", controller.Response.Headers.CacheControl.ToString());
        if (scenario == "ok")
        {
            var file = Assert.IsType<FileContentResult>(result);
            Assert.Equal("application/pdf", file.ContentType);
            Assert.EndsWith(".pdf", file.FileDownloadName);
            Assert.Equal(renderer.Bytes, file.FileContents);
            Assert.Equal(GeneratedAtUtc, renderer.GeneratedAtUtc);
            var unrelated = await controller.GetPublicPdf(fixture.Unrelated, db, default);
            Assert.IsType<FileContentResult>(unrelated);
        }
        else
        {
            var problem = Assert.IsType<ProblemDetails>(Assert.IsType<ObjectResult>(result).Value);
            Assert.Equal("pdf_generation_error", problem.Type);
            Assert.DoesNotContain("private fixture", problem.Detail);
        }
    }

    private static EmployeeSchedulePdfController Create(Exporter exporter, Renderer renderer, string? claim = "7")
        => new(exporter, renderer, new TestClock(), NullLogger<EmployeeSchedulePdfController>.Instance)
        {
            ControllerContext = new ControllerContext { HttpContext = new DefaultHttpContext
            {
                User = new ClaimsPrincipal(new ClaimsIdentity(claim is null ? [] : [new Claim("employee_id", claim)], "test")),
            } },
        };

    private sealed class TestClock : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => GeneratedAtUtc;
    }

    private sealed class Exporter : IGraphTemplateExportService
    {
        public Exception? Error { get; init; }
        public (int, int) Request { get; private set; }
        public (int, int)? PreviewRequest { get; private set; }
        public Task<(byte[] content, string fileName)> ExportPublishedGraphToXlsxAsync(int employeeId, int graphId, CancellationToken ct = default)
        {
            Request = (employeeId, graphId);
            return Error is null ? Task.FromResult((new byte[] { 1 }, "matrix.xlsx")) : Task.FromException<(byte[], string)>(Error);
        }
        public Task<(byte[] content, string fileName)> ExportPublishedPreviewToXlsxAsync(int containerId, int graphId, CancellationToken ct = default)
        {
            PreviewRequest = (containerId, graphId);
            return Error is null ? Task.FromResult((new byte[] { 1 }, "preview.xlsx")) : Task.FromException<(byte[], string)>(Error);
        }
        public Task<(byte[] content, string fileName)> ExportGraphToXlsxAsync(int containerId, int graphId, bool includeStyles, bool includeEmployees, CancellationToken ct = default)
            => throw new NotSupportedException();
        public Task<(byte[] content, string fileName)> ExportContainerToXlsxAsync(int containerId, bool includeStyles, bool includeEmployees, CancellationToken ct = default)
            => throw new NotSupportedException();
    }

    private sealed class Renderer : IScheduleWorksheetPdfRenderer
    {
        public byte[] Bytes { get; } = "%PDF-synthetic"u8.ToArray();
        public Exception? Error { get; init; }
        public DateTimeOffset GeneratedAtUtc { get; private set; }

        public byte[] Render(byte[] workbookBytes, DateTimeOffset generatedAtUtc, CancellationToken ct = default)
        {
            GeneratedAtUtc = generatedAtUtc;
            return Error is null ? Bytes : throw Error;
        }
    }
}
