using PdfSharp.Drawing;
using WebApi.Contracts.AppActivity;

namespace WebApi.Services;

public sealed partial class AppActivityPdfRenderer
{
    private sealed partial class Report
    {
        private void Outcomes(XGraphics g, AppActivityMetricsDto metrics, double left, double top, double width)
        {
            // Keep these as action counts, not a decomposition of (or replacement for) the aggregate KPI.
            var accepted = L("Accepted", "Zaakceptowano", "Прийнято");
            var closed = L("Rejected / cancelled", "Odrzucono / anulowano", "Відхилено / скасовано");
            var swaps = new[]
            {
                (L("Offers published", "Wystawiono", "Опубліковано"), metrics.SwapPublished, Blue),
                (accepted, metrics.SwapAccepted, Teal),
                (closed, metrics.SwapRejectedOrCancelled, Amber)
            };
            var corrections = new[]
            {
                (accepted, metrics.CorrectionAccepted, Teal),
                (closed, metrics.CorrectionRejectedOrCancelled, Amber)
            };
            const double gap = 10;
            var usable = width - gap;
            var swapWidth = usable * .59;
            Group(left, swapWidth, Glyph.Swap, Teal, PaleTeal,
                L("Swap action breakdown", "Szczegóły działań przy zamianach", "Розподіл дій з обмінами"), swaps);
            Group(left + swapWidth + gap, usable - swapWidth, Glyph.Correction, Amber, PaleAmber,
                L("Correction action breakdown", "Szczegóły działań przy korektach", "Розподіл дій з коректами"), corrections);

            void Group(double x, double w, Glyph glyph, XColor color, XColor tint,
                string title, (string Label, long? Value, XColor Tone)[] metrics)
            {
                Box(g, x, top, w, 62, 10, XColors.White, Soft);
                Icon(g, glyph, x + 8, top + 6, color, tint);
                Text(g, title, x + 39, top + 6, w - 48, 23, 11.6, Ink, true);
                var cellWidth = (w - 16 - 4 * (metrics.Length - 1)) / metrics.Length;
                for (var i = 0; i < metrics.Length; i++)
                {
                    var (label, value, tone) = metrics[i];
                    var cell = x + 8 + (cellWidth + 4) * i;
                    Box(g, cell, top + 33, cellWidth, 22, 6, Wash);
                    g.DrawEllipse(B(tone), cell + 6, top + 42, 4, 4);
                    var numWidth = Math.Min(38, cellWidth / 3);
                    Text(g, label, cell + 14, top + 33, cellWidth - numWidth - 17, 22, 9.2, Muted);
                    Text(g, Num(value), cell + cellWidth - numWidth - 5, top + 33, numWidth, 22, 12,
                        value.HasValue ? Ink : Muted, true, XStringFormats.CenterRight);
                }
            }
        }
    }
}
