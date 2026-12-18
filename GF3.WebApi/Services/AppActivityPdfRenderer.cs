using System.Globalization;
using PdfSharp;
using PdfSharp.Drawing;
using PdfSharp.Pdf;
using WebApi.Contracts.AppActivity;

namespace WebApi.Services;

/// <summary>Vector, identity-free print view of the same snapshot used by the dashboard.</summary>
public sealed partial class AppActivityPdfRenderer
{
    private static readonly TimeZoneInfo Warsaw = TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw");
    public byte[] Render(AppActivitySummaryDto snapshot, string locale, CancellationToken ct = default,
        AppActivitySeries series = AppActivitySeries.All)
    {
        ct.ThrowIfCancellationRequested();
        SchedulePdfFontResolver.ConfigureOnce();
        using var doc = new PdfDocument();
        var report = new Report(doc, snapshot, locale, ct);
        report.Draw(series);
        using var bytes = new MemoryStream();
        doc.Save(bytes, closeStream: false);
        return bytes.ToArray();
    }

    private sealed partial class Report(PdfDocument doc, AppActivitySummaryDto data, string locale, CancellationToken ct)
    {
        private const string Missing = "—";
        private const double Margin = 29;
        private const string Brand = "GF";
        private static readonly XColor Ink = C(0x18263A), Muted = C(0x536279), Soft = C(0xDEE4EC), Wash = C(0xF5F7FA),
            Violet = C(0x6853CE), Blue = C(0x316BBA), Teal = C(0x087D75), Amber = C(0xA65C11),
            PaleViolet = C(0xF1EEFD), PaleBlue = C(0xEEF4FD), PaleTeal = C(0xE8F6F2), PaleAmber = C(0xFDF3E6),
            Green = C(0x186B50), Rose = C(0xA64353);
        private readonly Copy l = Labels(locale);
        private readonly CultureInfo culture = CultureInfo.GetCultureInfo(locale switch { "uk" => "uk-UA", "pl" => "pl-PL", _ => "en-GB" });
        private readonly Dictionary<(double, bool), XFont> fonts = [];
        private readonly XPdfFontOptions fontOptions = new(PdfFontEncoding.Unicode);

        private string L(string en, string pl, string uk) => locale switch { "pl" => pl, "uk" => uk, _ => en };
        private static XColor C(int rgb) => XColor.FromArgb((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255);
        private static XBrush B(XColor color) => new XSolidBrush(color);
        private static XPen P(XColor color, double width = .7) => new(color, width);
        private XFont Font(double size, bool bold) => fonts.TryGetValue((size, bold), out var f) ? f
            : fonts[(size, bold)] = new XFont("GF3Schedule", size, bold ? XFontStyleEx.Bold : XFontStyleEx.Regular, fontOptions);
        private void Text(XGraphics g, string value, double x, double y, double w, double h, double size,
            XColor color, bool bold = false, XStringFormat? align = null)
        {
            if (string.IsNullOrEmpty(value)) return;
            var font = Font(size, bold);
            var extent = g.MeasureString(value, font).Width;
            if (extent > w) font = Font(Math.Max(5, Math.Floor(size * w / extent * 10) / 10), bold);
            g.DrawString(value, font, B(color), new XRect(x, y, w, h), align ?? XStringFormats.CenterLeft);
        }
        private static void Box(XGraphics g, double x, double y, double w, double h, double radius, XColor fill,
            XColor? stroke = null)
        {
            var r = Math.Min(radius * 2, Math.Min(w, h));
            if (r <= 0) return;
            if (stroke is { } line) g.DrawRoundedRectangle(P(line), B(fill), x, y, w, h, r, r);
            else g.DrawRoundedRectangle(B(fill), x, y, w, h, r, r);
        }
        private string Num(long? v) => v?.ToString("N0", culture) ?? Missing;
        private static string Time(double? seconds)
        {
            if (seconds is null or < 0 || !double.IsFinite(seconds.Value)) return Missing;
            var s = (long)Math.Round(seconds.Value, MidpointRounding.AwayFromZero);
            return FormattableString.Invariant($"{s / 3600}:{s / 60 % 60:00}:{s % 60:00}");
        }
        private string Stamp(DateTimeOffset? t) => t is { } value
            ? TimeZoneInfo.ConvertTime(value, Warsaw).ToString("dd MMM yyyy, HH:mm zzz", culture) : Missing;
        private string Span(DateTimeOffset? a, DateTimeOffset? b) => $"{Stamp(a)}   →   {Stamp(b)}";
        private string Period => data.Period switch
        {
            "day" => L("Day", "Dzień", "День"), "week" => L("Week", "Tydzień", "Тиждень"),
            "month" => L("Month", "Miesiąc", "Місяць"), "year" => L("Year", "Rok", "Рік"),
            "all" => L("All records", "Wszystkie dane", "Усі записи"), _ => L("Custom range", "Własny zakres", "Власний діапазон")
        };
        private string Recorded => L("* Recorded data only: the comparison windows have incomplete coverage.",
            "* Tylko zarejestrowane dane: pokrycie porównywanych okresów jest niepełne.",
            "* Лише за записаними даними: покриття періодів порівняння неповне.");
        private string Recent => L("Recent 30-day trend", "Trend ostatnich 30 dni", "Динаміка останніх 30 днів");
        private bool Separate => data.Comparison is { } c && (data.Period == "all" || c.FromUtc != data.FromUtc || c.ToUtc != data.ToUtc);
        private string Compared => L("vs previous period", "względem poprzedniego okresu", "до попереднього періоду");
        private static bool IsRecorded(AppActivityComparisonQualityDto? q) => q is not null &&
            new[]{q.Visits, q.MedianSeconds, q.Swaps, q.Corrections, q.TotalSeconds, q.ScheduleModifications,
                q.AutomaticModifications, q.ManualModifications}.Contains("recorded");
        private void Delta(XGraphics g, double x, double y, double width, double? v, string? quality)
        {
            // No baseline is not 0%. No star is applied unless there is an actual recorded-only trend.
            var finite = v is not null && double.IsFinite(v.Value);
            var label = finite ? v!.Value.ToString("+0.0;-0.0;0.0", culture) + "%" + (quality == "recorded" ? "*" : "") : Missing;
            var tint = !finite || v == 0 ? Wash : v > 0 ? PaleTeal : C(0xFBEFF0);
            var color = !finite || v == 0 ? Muted : v > 0 ? Green : Rose;
            var w = Math.Clamp(g.MeasureString(label, Font(10, true)).Width + 14, 26, width);
            Box(g, x + width - w, y, w, 18, 8, tint);
            Text(g, label, x + width - w + 3, y, w - 6, 18, 10, color, true, XStringFormats.Center);
        }
        private PdfPage Page(bool landscape)
        {
            ct.ThrowIfCancellationRequested();
            var page = doc.AddPage();
            page.Size = PageSize.A4;
            if (landscape) page.Orientation = PageOrientation.Landscape;
            return page;
        }
        private void Header(XGraphics g, PdfPage page, string title, string kicker, string dates, string? prior)
        {
            var w = page.Width.Point - 2 * Margin;
            Box(g, Margin, 19, 27, 21, 6, Ink);
            Text(g, Brand, Margin, 19, 27, 21, 11, XColors.White, true, XStringFormats.Center);
            Text(g, kicker.ToUpper(culture), Margin + 35, 18, w - 35, 22, 8.8, Muted, true);
            Text(g, title, Margin, 45, w * .53, 35, 30, Ink, true);
            var rightWidth = w * .46;
            var rx = Margin + w - rightWidth;
            Text(g, "Europe/Warsaw", rx, 21, rightWidth, 14, 9.5, Muted, false, XStringFormats.CenterRight);
            Text(g, dates, rx, 46, rightWidth, 15, 10.1, Ink, true, XStringFormats.CenterRight);
            if (prior is not null) Text(g, prior, rx, 63, rightWidth, 14, 9, Muted, false, XStringFormats.CenterRight);
        }
        private void Footer(XGraphics g, PdfPage page)
        {
            var bottom = page.Height.Point - 26;
            g.DrawLine(P(Soft), Margin, bottom, page.Width.Point - Margin, bottom);
            Text(g, Brand + "   /   app-gf.com", Margin, bottom + 3, 250, 17, 8.2, Muted, true);
            Text(g, doc.PageCount.ToString(culture), page.Width.Point - Margin - 50, bottom + 3, 50, 17,
                8.2, Muted, false, XStringFormats.CenterRight);
        }
        internal void Draw(AppActivitySeries series)
        {
            doc.Info.Title = Brand + " · " + l.Title;
            doc.Info.Author = Brand;
            doc.Info.Creator = Brand;
            Cover(series);
            if (Separate && data.Comparison is { } recent) Trend(recent);
            Appendix();
        }
    }
}
