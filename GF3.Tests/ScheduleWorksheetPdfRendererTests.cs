using System.Text;
using ClosedXML.Excel;
using PdfSharp.Drawing;
using PdfSharp.Pdf;
using PdfSharp.Pdf.IO;
using PdfSharp.Pdf.Content;
using PdfSharp.Pdf.Content.Objects;
using WebApi.Services;

namespace GF3.Tests;

public sealed class SchedulePdfFontFixture
{
    public SchedulePdfFontFixture() => SchedulePdfFontResolver.ConfigureOnce();
}

public sealed class ScheduleWorksheetPdfRendererTests : IClassFixture<SchedulePdfFontFixture>
{
    private static readonly DateTimeOffset WinterExport = new(2026, 12, 11, 14, 32, 0, TimeSpan.Zero);
    private static readonly DateTimeOffset SummerExport = new(2026, 7, 11, 14, 32, 0, TimeSpan.Zero);

    public ScheduleWorksheetPdfRendererTests(SchedulePdfFontFixture fixture) { }

    [Theory]
    [InlineData(2026, 10)]
    [InlineData(2026, 2)]
    [InlineData(2028, 2)]
    [InlineData(2026, 4)]
    public void Render_ProducesMatrixAndFooterOnThreeLandscapePages(int year, int month)
    {
        var bytes = new ScheduleWorksheetPdfRenderer().Render(CreateWorkbook(year, month), WinterExport);
        Assert.StartsWith("%PDF-", Encoding.ASCII.GetString(bytes));
        using var pdf = PdfReader.Open(new MemoryStream(bytes), PdfDocumentOpenMode.Import);
        Assert.Equal(3, pdf.PageCount);
        var days = DateTime.DaysInMonth(year, month);
        var texts = pdf.Pages.Cast<PdfPage>().Select(ReadPageText).ToArray();
        for (var index = 0; index < pdf.PageCount; index++)
        {
            var page = pdf.Pages[index];
            Assert.InRange(page.Width.Point, 841, 843);
            Assert.InRange(page.Height.Point, 594, 596);
            var columns = index < 2 ? 10 : 5;
            // Title, employee headers, repeated dates and all values, allowing two lines for long intervals.
            AssertFooter(page, texts[index], "11.12.2026 - 15:32");
            var matrixTexts = texts[index][..^2];
            Assert.InRange(matrixTexts.Length, 1 + columns + days * (1 + columns), 1 + columns + days * (1 + columns) + columns);
            Assert.Equal(texts[0][11], matrixTexts[1 + columns]);
        }
    }

    [Fact]
    public void Render_PaginatesByWidthsAndPreservesPlaceholderColumns()
    {
        using var workbook = new XLWorkbook(new MemoryStream(CreateWorkbook(2026, 10)));
        workbook.Worksheet(1).Columns(3, 27).Width = 5;
        using var stream = new MemoryStream();
        workbook.SaveAs(stream);
        var bytes = new ScheduleWorksheetPdfRenderer().Render(stream.ToArray(), SummerExport);
        using var pdf = PdfReader.Open(new MemoryStream(bytes), PdfDocumentOpenMode.Import);
        Assert.Equal(1, pdf.PageCount);
        var texts = ReadPageText(pdf.Pages[0]);
        AssertFooter(pdf.Pages[0], texts, "11.07.2026 - 16:32");
        Assert.All(texts[23..26], placeholder => Assert.Equal("0", placeholder));
    }

    [Fact]
    public void Render_PreservesColumnOrderAndCellOwnershipAcrossPageBoundaries()
    {
        using var workbook = new XLWorkbook(new MemoryStream(CreateWorkbook(2026, 10)));
        var worksheet = workbook.Worksheet(1);
        var manualColumns = new HashSet<int> { 3, 8, 12, 13, 27 };
        var headers = Enumerable.Range(3, 25).Select(column =>
            $"{(manualColumns.Contains(column) ? "Manual" : "Employee")} {column}").ToArray();
        var values = Enumerable.Range(3, 25).Select(column => $"Value {column}").ToArray();
        for (var index = 0; index < headers.Length; index++)
        {
            worksheet.Cell(1, index + 3).Value = headers[index];
            worksheet.Cell(2, index + 3).Value = values[index];
        }

        using var stream = new MemoryStream();
        workbook.SaveAs(stream);
        var bytes = new ScheduleWorksheetPdfRenderer().Render(stream.ToArray(), WinterExport);
        using var pdf = PdfReader.Open(new MemoryStream(bytes), PdfDocumentOpenMode.Import);
        Assert.Equal(3, pdf.PageCount);
        for (var pageIndex = 0; pageIndex < pdf.PageCount; pageIndex++)
        {
            var texts = ReadPageText(pdf.Pages[pageIndex]);
            var expectedCount = pageIndex == 2 ? 5 : 10;
            Assert.Equal(headers.Skip(pageIndex * 10).Take(expectedCount), texts.Skip(1).Take(expectedCount));
            Assert.Equal(values.Skip(pageIndex * 10).Take(expectedCount), texts.Skip(2 + expectedCount).Take(expectedCount));
        }
    }

    [Fact]
    public void Render_RejectsEmptyMalformedWrongSheetAndOversizedColumns()
    {
        var renderer = new ScheduleWorksheetPdfRenderer();
        Assert.Throws<ArgumentException>(() => renderer.Render([], WinterExport));
        Assert.ThrowsAny<Exception>(() => renderer.Render([1, 2, 3], WinterExport));
        using var workbook = new XLWorkbook(new MemoryStream(CreateWorkbook(2026, 10)));
        workbook.Worksheet(1).PageSetup.PrintAreas.Clear();
        using var stream = new MemoryStream();
        workbook.SaveAs(stream);
        Assert.Throws<InvalidOperationException>(() => renderer.Render(stream.ToArray(), WinterExport));
        workbook.Worksheet(1).PageSetup.PrintAreas.Add("B1:AA32");
        workbook.Worksheet(1).Column(3).Width = 200;
        using var oversizedStream = new MemoryStream();
        workbook.SaveAs(oversizedStream);
        Assert.Throws<InvalidOperationException>(() => renderer.Render(oversizedStream.ToArray(), WinterExport));
        Assert.Throws<OperationCanceledException>(() => renderer.Render(CreateWorkbook(2026, 10), WinterExport, new CancellationToken(true)));
    }

    internal static string[] ReadPageText(PdfPage page)
        => ContentReader.ReadContent(page).OfType<COperator>()
            .Where(operation => operation.OpCode.Name == "Tj")
            .Select(operation => ((CString)operation.Operands[0]).Value)
            .ToArray();

    private static void AssertFooter(PdfPage page, string[] texts, string expectedTimestamp)
    {
        Assert.Equal("powered by app-gf.com", texts[^2]);
        Assert.Equal($"schedule from: {expectedTimestamp}", texts[^1]);
        Assert.DoesNotContain(texts[..^2], text => text == texts[^2] || text == texts[^1]);

        var operations = ContentReader.ReadContent(page).OfType<COperator>().ToArray();
        var positions = operations.Where(operation => operation.OpCode.Name == "Td").TakeLast(2).ToArray();
        var fontSize = Number(operations.Last(operation => operation.OpCode.Name == "Tf").Operands[1]);
        Assert.Equal(6, fontSize);
        var font = new XFont("GF3Schedule", fontSize);
        var firstBaseline = Number(positions[0].Operands[1]);
        var secondBaseline = firstBaseline + Number(positions[1].Operands[1]);
        var ascent = font.GetHeight() * font.CellAscent / font.CellSpace;
        var descent = font.GetHeight() * font.CellDescent / font.CellSpace;
        var remainingPageSpace = page.Height.Point - (595.276 - 18);
        Assert.True(secondBaseline > descent);
        Assert.True(firstBaseline > secondBaseline);
        Assert.True(firstBaseline + ascent < remainingPageSpace);

        using var graphics = XGraphics.CreateMeasureContext(new XSize(page.Width.Point, page.Height.Point),
            XGraphicsUnit.Point, XPageDirection.Downwards);
        var firstX = Number(positions[0].Operands[0]);
        var secondX = firstX + Number(positions[1].Operands[0]);
        Assert.True(secondX >= 18);
        Assert.Equal(page.Width.Point - 18, firstX + graphics.MeasureString(texts[^2], font).Width, 3);
        Assert.Equal(page.Width.Point - 18, secondX + graphics.MeasureString(texts[^1], font).Width, 3);
    }

    private static double Number(CObject operand) => operand switch
    {
        CReal real => real.Value,
        CInteger integer => integer.Value,
        _ => throw new InvalidOperationException("Expected a PDF number."),
    };

    internal static byte[] CreateWorkbook(int year, int month)
    {
        using var workbook = new XLWorkbook();
        var matrix = workbook.AddWorksheet("Synthetic schedule");
        matrix.PageSetup.PrintAreas.Add("B1:AA32");
        matrix.Column(2).Width = 9.715156;
        matrix.Columns(3, 9).Width = 11.142857;
        matrix.Columns(10, 11).Width = 15.142857;
        matrix.Column(12).Width = 15.428571;
        matrix.Columns(13, 15).Width = 11.142857;
        matrix.Column(16).Width = 15.428571;
        matrix.Column(17).Width = 15.142857;
        matrix.Column(18).Width = 20;
        matrix.Columns(19, 27).Width = 9.574531;
        matrix.Row(1).Height = 100;
        matrix.Rows(2, 32).Height = 17;
        matrix.Cell("B1").Value = "GF3";
        for (var column = 3; column <= 27; column++)
        {
            matrix.Cell(1, column).Value = column < 25 ? $"Łąś Employee {column - 2}" : "0";
            for (var day = 1; day <= DateTime.DaysInMonth(year, month); day++)
            {
                matrix.Cell(day + 1, 2).Value = new DateTime(year, month, day);
                matrix.Cell(day + 1, column).Value = day == 2 ? "08:00 - 12:00, 14:00 - 18:00" : "-";
            }
        }
        workbook.AddWorksheet("Synthetic - Statistic").Cell("A1").Value = "NEVER PRINT STATISTICS";
        using var output = new MemoryStream();
        workbook.SaveAs(output);
        return output.ToArray();
    }
}
