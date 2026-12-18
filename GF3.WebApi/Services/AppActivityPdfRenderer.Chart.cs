using PdfSharp.Drawing;
using WebApi.Contracts.AppActivity;

namespace WebApi.Services;

public sealed partial class AppActivityPdfRenderer
{
    private sealed partial class Report
    {
        private sealed record LineSeries(AppActivitySeries Flag, string Label, XColor Color, XDashStyle Dash,
            Func<AppActivityPointDto,double?> Value);
        private void DrawChart(XGraphics g, AppActivitySeries mask, double x, double y, double w, double h)
        {
            Box(g,x,y,w,h,12,XColors.White,Soft);
            Text(g,l.Series,x+15,y+8,w-30,25,16,Ink,true);
            var legend = new[]{
                new LineSeries(AppActivitySeries.Visits,l.Visits,Violet,XDashStyle.Solid,p=>p.Visits),
                new LineSeries(AppActivitySeries.MedianSession,l.Median,Blue,XDashStyle.Dash,p=>p.MedianSeconds/60d),
                new LineSeries(AppActivitySeries.Swaps,l.Swaps,Teal,XDashStyle.DashDot,p=>p.Swaps),
                new LineSeries(AppActivitySeries.Corrections,l.Corrections,Amber,XDashStyle.Dot,p=>p.Corrections)
            }.Where(s=>(mask&s.Flag)!=0).ToArray();
            static XPen LinePen(LineSeries s,double width) => new(s.Color,width) { DashStyle=s.Dash };
            var points=data.Series;
            var noInfo=legend.Length==0 || !legend.Any(s=>points.Any(p=>s.Value(p) is >= 0));
            if (noInfo)
            {
                Box(g,x+14,y+42,w-28,h-86,8,Wash);
                Text(g,legend.Length==0 ? L("No series selected","Nie wybrano serii","Не вибрано рядів")
                    : points.Count==0 ? l.NoSeries : L("No measurements for the selected series.","Brak pomiarów dla wybranych serii.","Немає вимірювань для вибраних рядів."),x+25,y+80,w-50,42,14,Muted,false,XStringFormats.Center);
            }
            else
            {
                var countAxis=legend.Any(s=>s.Flag!=AppActivitySeries.MedianSession);
                var timeAxis=legend.Any(s=>s.Flag==AppActivitySeries.MedianSession);
                var pl=x+49; var pr=x+w-46; var pt=y+56; var pb=y+h-51;
                var countMax=Max(legend.Where(s=>s.Flag!=AppActivitySeries.MedianSession),points);
                var timeMax=Max(legend.Where(s=>s.Flag==AppActivitySeries.MedianSession),points);
                var countStep=Tick(countMax); var timeStep=Tick(timeMax);
                if (countAxis) Text(g,L("Count","Liczba","Кількість"),x+14,y+32,135,16,9,Muted);
                if (timeAxis) Text(g,L("Minutes","Minuty","Хвилини"),x+w-158,y+32,145,16,9,Blue,false,XStringFormats.CenterRight);
                for (var j=0;j<=4;j++)
                {
                    var ty=pb-(pb-pt)*j/4;
                    g.DrawLine(P(j==0 ? C(0xBDC8D6) : Soft,.6),pl,ty,pr,ty);
                    if (countAxis) Text(g,(j*countStep).ToString("N0",culture),x+4,ty-7,pl-x-10,14,8.5,Muted,false,XStringFormats.CenterRight);
                    if (timeAxis) Text(g,(j*timeStep).ToString("0.####",culture),pr+4,ty-7,x+w-pr-6,14,8.5,Blue);
                }
                double X(int i) => points.Count<=1 ? (pl+pr)/2 : pl+(pr-pl)*i/(points.Count-1);
                foreach(var s in legend)
                {
                    var ceiling=(s.Flag==AppActivitySeries.MedianSession ? timeStep : countStep)*4;
                    var pen=LinePen(s,1.8);
                    var segment=new List<XPoint>();
                    // Emit each continuous segment as one path so dashed patterns survive dense series.
                    void Flush()
                    {
                        if (segment.Count>1)
                        {
                            var curve=Smooth(segment);
                            if (s.Flag==AppActivitySeries.Visits)
                            {
                                var area=Smooth(segment);
                                area.AddLine(segment[^1],new XPoint(segment[^1].X,pb));
                                area.AddLine(segment[^1].X,pb,segment[0].X,pb);
                                area.CloseFigure();
                                g.DrawPath(B(XColor.FromArgb(20,133,0,250)),area);
                            }
                            g.DrawPath(pen,curve);
                        }
                        else if(segment.Count==1)
                        {
                            var p=segment[0];
                            g.DrawEllipse(P(s.Color,1.1),B(XColors.White),p.X-2,p.Y-2,4,4);
                        }
                        segment.Clear();
                    }
                    for (int i=0;i<points.Count;i++)
                    {
                        ct.ThrowIfCancellationRequested();
                        if (s.Value(points[i]) is not { } val || !double.IsFinite(val) || val<0)
                        {
                            Flush();
                            continue;
                        }
                        var point=new XPoint(X(i),pb-(pb-pt)*val/ceiling);
                        segment.Add(point);
                    }
                    Flush();
                }
                var ticks=Enumerable.Range(0,Math.Min(5,points.Count))
                    .Select(i=>(int)Math.Round((points.Count-1)*i/(double)Math.Max(1,Math.Min(5,points.Count)-1))).Distinct();
                foreach(var i in ticks)
                {
                    var local=TimeZoneInfo.ConvertTime(points[i].FromUtc,Warsaw);
                    var shortBuckets=points[0].ToUtc-points[0].FromUtc<=TimeSpan.FromHours(2)
                        && points[^1].FromUtc-points[0].FromUtc<TimeSpan.FromDays(2);
                    var fmt=shortBuckets ? (Warsaw.IsAmbiguousTime(local.DateTime) ? "HH:mm zzz" : "HH:mm")
                        : points[^1].FromUtc-points[0].FromUtc>TimeSpan.FromDays(370) ? "MM/yyyy" : "dd MMM";
                    Text(g,local.ToString(fmt,culture),X(i)-34,pb+3,68,16,8.5,Muted,false,XStringFormats.Center);
                }
            }
            var lx=x+15;
            foreach(var s in legend)
            {
                var labelW=g.MeasureString(s.Label,Font(9.4,false)).Width;
                var lw=labelW+31;
                Box(g,lx,y+h-25,lw,17,7,Wash);
                g.DrawLine(LinePen(s,1.5),lx+5,y+h-16.5,lx+19,y+h-16.5);
                Text(g,s.Label,lx+23,y+h-25,lw-25,17,9.4,Ink);
                lx+=lw+5;
            }
        }
        private static double Max(IEnumerable<LineSeries> series,IReadOnlyList<AppActivityPointDto> points)
            => series.SelectMany(s=>points.Select(p=>s.Value(p))).Where(v=>v is >=0 && double.IsFinite(v.Value))
                .Select(v=>v!.Value).DefaultIfEmpty().Max();
        // Use the same non-overshooting interpolation and axes as the on-screen ActivityChart.
        private static XGraphicsPath Smooth(List<XPoint> run)
        {
            var path=new XGraphicsPath();
            double Edge(int i) => (run[i+1].Y-run[i].Y)/(run[i+1].X-run[i].X);
            double Slope(int i)
            {
                var a=i==0 ? Edge(0) : Edge(i-1);
                var b=i==run.Count-1 ? a : Edge(i);
                return a*b>0 ? 2*a*b/(a+b) : 0;
            }
            for (int i=1;i<run.Count;i++)
            {
                var a=run[i-1]; var b=run[i]; var dx=(b.X-a.X)/3;
                path.AddBezier(a,new XPoint(a.X+dx,a.Y+Slope(i-1)*dx),
                    new XPoint(b.X-dx,b.Y-Slope(i)*dx),b);
            }
            return path;
        }
        private static double Tick(double maximum)
        {
            var rough=Math.Max(1,maximum/4);
            var magnitude=Math.Pow(10,Math.Floor(Math.Log10(rough)));
            return Math.Ceiling(magnitude*new[]{1d,2,2.5,5,10}.First(f=>f*magnitude>=rough));
        }
    }
}
