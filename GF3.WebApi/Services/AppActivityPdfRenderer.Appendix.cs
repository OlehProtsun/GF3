using PdfSharp.Drawing;

namespace WebApi.Services;

public sealed partial class AppActivityPdfRenderer
{
    private sealed partial class Report
    {
        private void Appendix()
        {
            // Complete exact values remain available even for a hidden or unmeasured chart series.
            const int perPage=27;
            for (var start=0; start<Math.Max(1,data.Series.Count); start+=perPage)
            {
                var page=Page(false);
                using var g=XGraphics.FromPdfPage(page);
                var w=page.Width.Point-2*Margin;
                Header(g,page,l.Series,L("Data appendix","Tabela danych","Таблиця даних"),
                    Period,null);
                var headings=new[]{l.Interval,L("Interval end¹","Koniec przedziału¹","Кінець інтервалу¹"),l.Visits,l.Median,l.Swaps,l.Corrections};
                var cols=new[]{Margin,Margin+125,Margin+250,Margin+322,Margin+391,Margin+460,Margin+w};
                Box(g,Margin,98,w,24,7,Wash);
                for (var i=0;i<headings.Length;i++)
                    Text(g,headings[i],cols[i]+5,99,cols[i+1]-cols[i]-10,21,9.5,Ink,true,
                        i<2 ? XStringFormats.CenterLeft : XStringFormats.CenterRight);
                if (data.Series.Count==0) Text(g,l.NoSeries,Margin+5,128,w-10,23,11,Muted);
                var end=Math.Min(start+perPage,data.Series.Count);
                for (var i=start;i<end;i++)
                {
                    ct.ThrowIfCancellationRequested();
                    var p=data.Series[i];
                    var vals=new[]{Stamp(p.FromUtc),Stamp(p.ToUtc),Num(p.Visits),Time(p.MedianSeconds),Num(p.Swaps),Num(p.Corrections)};
                    var y=124+(i-start)*19.5;
                    if ((i-start)%2!=0) g.DrawRectangle(B(C(0xFAFBFC)),Margin,y,w,19.5);
                    for (int c=0;c<vals.Length;c++)
                        Text(g,vals[c],cols[c]+5,y,cols[c+1]-cols[c]-10,19,c<2 ? 9 : 10,vals[c]==Missing ? Muted : Ink,
                            false,c<2 ? XStringFormats.CenterLeft : XStringFormats.CenterRight);
                }
                var by = Math.Max(170,134+(end-start)*19.5);
                Box(g,Margin,by,w,123,9,Wash);
                Text(g,l.Coverage,Margin+11,by+5,w-22,21,13,Ink,true);
                var coverage=new[]{(l.Visits,data.Coverage.VisitsFromUtc),(l.Sessions,data.Coverage.SessionsFromUtc),
                    (l.Changes,data.Coverage.ModificationsFromUtc)};
                foreach(var (entry,i) in coverage.Select((c,i)=>(c,i)))
                {
                    Text(g,entry.Item1,Margin+12,by+29+i*16,w*.46,16,10,Muted);
                    Text(g,Stamp(entry.Item2),Margin+w*.5,by+29+i*16,w*.5-12,16,10,Ink,false,XStringFormats.CenterRight);
                }
                if(data.Coverage.IsPartial) Text(g,l.Partial,Margin+12,by+80,w-24,16,9,Muted);
                Text(g,l.Missing+"   ·   "+l.Duration+"   ·   "+L("¹ End not included.","¹ Koniec bez wskazanej chwili.","¹ Кінець не включено."),Margin+12,by+100,w-24,16,9,Muted);
                Footer(g,page);
            }
        }
    }
}
