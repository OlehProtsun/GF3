using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using PdfSharp.Pdf;
using PdfSharp.Pdf.IO;
using WebApi.Contracts.AppActivity;
using WebApi.Services;

namespace GF3.Tests;

public sealed class AppActivityPdfTests
{
    [Theory]
    [InlineData("pl", "Aktywność w aplikacji", "Zmiany w grafiku")]
    [InlineData("uk", "Активність у застосунку", "Зміни графіка")]
    [InlineData("en", "App activity", "Schedule modifications")]
    public void ReportPaginatesAllBucketsAndEmbedsUnicodeText(string locale, string title, string modifications)
    {
        var report=Sample(60);
        using var doc=Open(report,locale);
        Assert.Equal("GF · " + title, doc.Info.Title);
        Assert.Equal("GF", doc.Info.Author);
        Assert.Equal("GF", doc.Info.Creator);
        Assert.Equal(4, doc.PageCount); // 1 landscape dashboard; 27 + 27 + 6 complete rows.
        Assert.True(doc.Pages[0].Width>doc.Pages[0].Height);
        Assert.All(doc.Pages.Cast<PdfPage>().Skip(1),p=>Assert.True(p.Width<p.Height));
        var cover=Text(doc.Pages[0]);
        Assert.Contains(title,cover);
        Assert.Contains(modifications,cover);
        Assert.Contains("Europe/Warsaw",cover);
        foreach (var page in doc.Pages.Cast<PdfPage>())
        {
            var fonts = page.Elements.GetDictionary("/Resources")!.Elements.GetDictionary("/Font")!;
            Assert.Contains(fonts.Elements.Keys, key =>
                fonts.Elements.GetDictionary(key)?.Elements.GetDictionary("/ToUnicode")?.Stream is not null);
            var content=Text(page);
            Assert.Contains("GF",content);
            Assert.Contains("GF   /   app-gf.com",content);
            Assert.DoesNotContain("GF3",string.Join("",content));
            Assert.DoesNotContain("PrivateRankingSample",string.Join("",content));
        }
        // Every last bucket, including a zero, remains recoverable as actual text, not a picture.
        Assert.Contains("59",Text(doc.Pages[3]));
        Assert.Contains("0:00:59",Text(doc.Pages[3]));
    }

    [Theory]
    [InlineData(AppActivitySeries.All, true, true, false)]
    [InlineData(AppActivitySeries.Visits | AppActivitySeries.Swaps, true, false, false)]
    [InlineData(AppActivitySeries.MedianSession, false, true, false)]
    [InlineData(AppActivitySeries.None, false, false, true)]
    public void SeriesSelectionChangesChartAndAxesButNotKpisOrAppendix(AppActivitySeries series,bool counts,bool minutes,bool none)
    {
        var report=Sample(4);
        using var doc=Open(report,"en",series);
        using var all=Open(report,"en");
        var cover=Text(doc.Pages[0]);
        Assert.Equal(counts,cover.Contains("Count"));
        Assert.Equal(minutes,cover.Contains("Minutes"));
        Assert.Equal(none,cover.Contains("No series selected"));
        Assert.Equal(series.HasFlag(AppActivitySeries.Visits) ? 2 : 1,cover.Count(x=>x=="Visits")); // KPI + chart key
        Assert.Equal(series.HasFlag(AppActivitySeries.MedianSession) ? 2 : 1,cover.Count(x=>x=="Median session"));
        Assert.Contains("0:00:30",cover);
        Assert.Equal(Text(all.Pages[1]),Text(doc.Pages[1]));
        Assert.Contains("Interval end¹",Text(doc.Pages[1]));
    }

    [Fact]
    public void MarkersDifferentiateRecordedCompleteAndUnavailableWithoutLosingZero()
    {
        var report=Sample(3);
        using var doc=Open(report,"en");
        var cover=Text(doc.Pages[0]);
        Assert.Contains("+12.5%*",cover); // total
        Assert.Contains("0.0%",cover);      // automatic: measured change is exactly zero
        Assert.Contains("-25.0%",cover);    // manual
        Assert.Contains("—",cover);       // no baseline for other metrics
        Assert.Contains(cover,t=>t.Contains("* Recorded data only", StringComparison.Ordinal));
        Assert.Contains("0",Text(doc.Pages[1]));
        Assert.Contains("—",Text(doc.Pages[1]));
    }

    [Fact]
    public void LifetimeCardsHaveNoBorrowedTrendAndTimedReportUsesActualRecentNumerators()
    {
        var r=Sample(3);
        var report=r with { Period="all",FromUtc=null,Metrics=r.Metrics with {ScheduleModifications=777},
            ChangePercent=new(null,null,null,null,null)};
        using var doc=Open(report,"en");
        var cover=Text(doc.Pages[0]); var trend=Text(doc.Pages[1]);
        Assert.Equal(3,doc.PageCount);
        Assert.Contains("777",cover);
        Assert.DoesNotContain(cover,s=>s.Contains('%'));
        Assert.Contains("Recent 30-day trend",trend);
        Assert.Contains("14",trend); // 30D numerator from Comparison.Metrics, not 777
        Assert.DoesNotContain("777",trend);
        Assert.Contains("+12.5%*",trend);
        Assert.Contains("0.0%",trend);
        Assert.Contains("-25.0%",trend);
        Assert.Contains(trend,t=>t.StartsWith("* Recorded data only"));
    }

    [Theory]
    [InlineData("en","Swap action breakdown","Correction action breakdown","Offers published","Accepted","Rejected / cancelled")]
    [InlineData("pl","Szczegóły działań przy zamianach","Szczegóły działań przy korektach","Wystawiono","Zaakceptowano","Odrzucono / anulowano")]
    [InlineData("uk","Розподіл дій з обмінами","Розподіл дій з коректами","Опубліковано","Прийнято","Відхилено / скасовано")]
    public void CoverShowsAllFiveSelectedActionsInLocalizedCopyableTextEvenIfTheChartIsHidden(
        string locale,string swaps,string corrections,string published,string accepted,string rejected)
    {
        var r=Sample(3);
        // Current window values deliberately differ from the comparison, preventing accidental relabelling.
        var m=r.Metrics with { SwapPublished=8,SwapAccepted=4,SwapRejectedOrCancelled=2,
            CorrectionAccepted=13,CorrectionRejectedOrCancelled=6 };
        using var doc=Open(r with { Metrics=m },locale,AppActivitySeries.None);
        var cover=Text(doc.Pages[0]);
        Assert.Equal(new[]{published,"8",accepted,"4",rejected,"2",corrections,accepted,"13",rejected,"6"},
            cover.Skip(Array.IndexOf(cover,swaps)+1).Take(11).ToArray());
        var appendix=Text(doc.Pages[1]);
        Assert.DoesNotContain(swaps,appendix);
        Assert.DoesNotContain(corrections,appendix);
    }

    [Theory]
    [InlineData("all")]
    [InlineData("custom")]
    public void SeparateComparisonUsesScopedOutcomeCountsWithoutCopyingLifetimeOrSelectedTotals(string period)
    {
        var r=Sample(3);
        var selected=r.Metrics with {SwapPublished=19,SwapAccepted=15,SwapRejectedOrCancelled=11,
            CorrectionAccepted=14,CorrectionRejectedOrCancelled=9};
        var matched=r.Metrics with {SwapPublished=7,SwapAccepted=3,SwapRejectedOrCancelled=null,
            CorrectionAccepted=0,CorrectionRejectedOrCancelled=1};
        var report=r with
        {
            Period=period,
            FromUtc=period=="all"?null:r.FromUtc,
            Metrics=selected,
            Comparison=r.Comparison! with {ToUtc=r.ToUtc.AddHours(-1),Metrics=matched},
            ChangePercent=new(null,null,null,null,null)
        };
        using var doc=Open(report,"en");
        Assert.Equal(3,doc.PageCount);
        Assert.Equal(new[]{"19","15","11","14","9"},OutcomeValues(Text(doc.Pages[0])));
        Assert.Equal(new[]{"7","3","—","0","1"},OutcomeValues(Text(doc.Pages[1])));
    }

    private static string[] OutcomeValues(string[] page)
    {
        var start=Array.IndexOf(page,"Swap action breakdown");
        Assert.True(start>=0);
        Assert.Equal("Correction action breakdown",page[start+7]);
        return new[]{page[start+2],page[start+4],page[start+6],page[start+9],page[start+11]};
    }

    [Fact]
    public void EmptyAndUnmeasuredIntervalsAreNotReportedAsZeroSeries()
    {
        var r=Sample(4);
        var gap=r with { Series=r.Series.Select(p=>p with {MedianSeconds=null}).ToArray() };
        using var empty=Open(r with {Series=[]},"en");
        using var unmeasured=Open(gap,"en",AppActivitySeries.MedianSession);
        Assert.Contains("No intervals recorded.",Text(empty.Pages[1]));
        Assert.Contains("No intervals recorded.",Text(empty.Pages[0]));
        Assert.All(OutcomeValues(Text(empty.Pages[0])),value=>Assert.Equal("—",value));
        Assert.Contains("No measurements for the selected series.",Text(unmeasured.Pages[0]));
        Assert.Contains("—",Text(unmeasured.Pages[1]));
    }

    [Fact]
    public void CancelledExportDoesNotStartRendering()
    {
        Assert.Throws<OperationCanceledException>(() =>
            new AppActivityPdfRenderer().Render(null!, "en", new CancellationToken(canceled: true)));
    }

    private static AppActivitySummaryDto Sample(int n)
    {
        var start=DateTimeOffset.Parse("2026-03-29T00:00:00Z");
        var points=Enumerable.Range(0,n).Select(i=>new AppActivityPointDto(start.AddHours(i),start.AddHours(i+1),
            i,i==0?null:i,0,2)).ToArray();
        var m=new AppActivityMetricsDto(1770,0,120,1770,59,30,1,59,10,4,14);
        var delta=new AppActivityDeltaDto(null,null,null,null,null,12.5,0,-25);
        var q=new AppActivityComparisonQualityDto(null,null,null,null,null,"recorded","complete","complete");
        var cmp=new AppActivityComparisonDto(start,start.AddHours(n),start.AddHours(-n),start,m,delta,q);
        return new("custom","Europe/Warsaw",start,start.AddHours(n),start.AddHours(-n),start,m,delta,points,
            new(start,start,start,false),[new("PrivateRankingSample",300)],cmp);
    }

    private static PdfDocument Open(AppActivitySummaryDto report,string locale,AppActivitySeries series=AppActivitySeries.All)
        => PdfReader.Open(new MemoryStream(new AppActivityPdfRenderer().Render(report,locale,default,series),writable:false),
            PdfDocumentOpenMode.Import);

    // Check the actual copyable strings in the print file. PDFsharp's Tj is encoded in the embedded
    // Carlito font's 16-bit glyph IDs; its ToUnicode mapping (not Latin-1) is the text contract.
    private static string[] Text(PdfPage page)
    {
        var map=new Dictionary<int,char>();
        var font=page.Elements.GetDictionary("/Resources")!.Elements.GetDictionary("/Font")!;
        foreach(var key in font.Elements.Keys)
        {
            var cmap=Encoding.ASCII.GetString(font.Elements.GetDictionary(key)!.Elements.GetDictionary("/ToUnicode")!.Stream.UnfilteredValue);
            foreach(Match m in Regex.Matches(cmap,@"(?m)^<([0-9A-Fa-f]{4})><([0-9A-Fa-f]{4})><([0-9A-Fa-f]{4})>"))
            {
                var a=Convert.ToInt32(m.Groups[1].Value,16); var b=Convert.ToInt32(m.Groups[2].Value,16);
                var u=Convert.ToInt32(m.Groups[3].Value,16);
                for(var i=a;i<=b;i++) map[i]=(char)(u+i-a);
            }
        }
        var content=Encoding.ASCII.GetString(page.Contents.CreateSingleContent().Stream.UnfilteredValue);
        return Regex.Matches(content,@"<([0-9a-fA-F\s]+)>\s*Tj").Select(m=>
        {
            var hex=Regex.Replace(m.Groups[1].Value,@"\s","");
            var txt=new StringBuilder(hex.Length/4);
            for(var i=0;i<hex.Length;i+=4)
                txt.Append(map[int.Parse(hex.AsSpan(i,4),NumberStyles.HexNumber,CultureInfo.InvariantCulture)]);
            return txt.ToString();
        }).ToArray();
    }
}
