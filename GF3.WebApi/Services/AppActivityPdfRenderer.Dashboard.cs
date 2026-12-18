using PdfSharp.Drawing;
using WebApi.Contracts.AppActivity;

namespace WebApi.Services;

public sealed partial class AppActivityPdfRenderer
{
    private sealed partial class Report
    {
        private enum Glyph { Clock, Calendar, Visits, Swap, Correction, Min, Max, Sessions, Chart }
        private static void Icon(XGraphics g, Glyph id, double x, double y, XColor color, XColor tint)
        {
            Box(g, x, y, 24, 24, 7, tint);
            x += 5; y += 5;
            var p = P(color, 1.15);
            void Line(double x1, double y1, double x2, double y2) => g.DrawLine(p, x + x1, y + y1, x + x2, y + y2);
            switch (id)
            {
                case Glyph.Clock:
                    g.DrawEllipse(p, x + 1, y + 1, 12, 12); Line(7,3.5,7,7.3); Line(7,7.3,10,9); break;
                case Glyph.Calendar:
                    g.DrawRoundedRectangle(p,x+1,y+2,12,11,3,3); Line(1,5.5,13,5.5); Line(4,1,4,4); Line(10,1,10,4);
                    Line(4,9,6.2,11); Line(6.2,11,10,7.8); break;
                case Glyph.Visits:
                    g.DrawEllipse(p,x+5,y+1,4.2,4.2);
                    g.DrawArc(p,x+1.6,y+7,11,9,180,180); break;
                case Glyph.Swap:
                    Line(1,4,12,4); Line(9,1,12,4); Line(12,4,9,7);
                    Line(13,10,2,10); Line(2,10,5,7); Line(2,10,5,13); break;
                case Glyph.Correction:
                    Line(2,10,9.8,2.2); Line(9.8,2.2,12.4,4.8); Line(12.4,4.8,4.7,12.5);
                    Line(4.7,12.5,1.4,13.2); Line(1.4,13.2,2,10); Line(8.5,3.5,11.1,6.1); break;
                case Glyph.Min: case Glyph.Max:
                    var sign = id == Glyph.Min ? 1 : -1;
                    Line(1.3,7-sign*3.5,5.4,7+sign*.5); Line(5.4,7+sign*.5,8,7-sign*1.6);
                    Line(8,7-sign*1.6,12.5,7+sign*3.4); Line(12.5,7+sign*3.4,12.5,7-sign*.6);
                    Line(12.5,7+sign*3.4,8.5,7+sign*3.4); break;
                case Glyph.Sessions:
                    g.DrawRoundedRectangle(p,x+1,y+5,9,8,2,2); Line(4,2,13,2); Line(13,2,13,10); break;
                default:
                    Line(1,11,5.2,6); Line(5.2,6,8.5,9); Line(8.5,9,13,2.5); break;
            }
        }

        private void Cover(AppActivitySeries series)
        {
            var page = Page(true);
            using var g = XGraphics.FromPdfPage(page);
            var (m, d) = (data.Metrics, data.ChangePercent);
            var q = Separate ? null : data.Comparison?.Quality;
            var inline = data.Period != "all" && !Separate;
            var width = page.Width.Point - Margin * 2;
            var left = Margin;
            var x2 = left + 277;
            var prior = inline && data.PreviousFromUtc.HasValue
                ? l.Previous + ": " + Span(data.PreviousFromUtc, data.PreviousToUtc)
                : Separate ? L("Comparison on page 2", "Porównanie na stronie 2", "Порівняння на сторінці 2") : null;
            Header(g, page, l.Title, Period,
                (data.FromUtc ?? data.Series.FirstOrDefault()?.FromUtc) is { } from ? Span(from, data.ToUtc) : Period + "   →   " + Stamp(data.ToUtc), prior);

            // Two headline cards: dashboard totals, never substituted with recent-window numerators.
            const double top = 86, heroH = 103;
            Box(g,left,top,267,heroH,13,PaleViolet);
            Icon(g,Glyph.Clock,left+13,top+12,Violet,XColors.White);
            Text(g,l.Active,left+46,top+10,204,27,13,Ink,true);
            Text(g,Time(m.TotalSeconds),left+14,top+42,inline ? 172 : 239,35,31,Ink,true);
            if (inline) Delta(g,left+185,top+52,67,d.TotalSeconds,q?.TotalSeconds);
            Text(g,l.Sessions+": "+Num(m.MeasuredSessions)+"   ·   "+l.Duration,left+15,top+80,238,16,9,Muted);
            var w2 = left + width - x2;
            Box(g,x2,top,w2,heroH,13,XColors.White,Soft);
            Icon(g,Glyph.Calendar,x2+12,top+12,Teal,PaleTeal);
            Text(g,l.Changes,x2+45,top+10,w2-60,26,13,Ink,true);
            var split = x2 + 140;
            Text(g,Num(m.ScheduleModifications),x2+13,top+42,inline ? 58 : 117,30,26,Ink,true);
            if (inline) Delta(g,x2+74,top+49,57,d.ScheduleModifications,q?.ScheduleModifications);
            g.DrawLine(P(Soft),split,top+43,split,top+89);
            var bx = split + 14;
            var bw = x2+w2-14-bx;
            // A missing component is not a zero share; never draw a ratio for incomplete input.
            Box(g,bx,top+42,bw,6,3,Wash);
            if (m.AutomaticModifications is >= 0 and { } a && m.ManualModifications is >= 0 and { } b && (double)a+b>0)
            {
                var aw = bw * (a / ((double)a+b));
                if (aw>0) Box(g,bx,top+42,aw,6,3,Teal);
                if (bw-aw>0) Box(g,bx+aw,top+42,bw-aw,6,3,Amber);
            }
            void Component(double x, string label, long? count, double? change, string? quality, XColor color)
            {
                var cw = (bw-12)/2;
                g.DrawEllipse(B(color),x,top+59,5.5,5.5);
                Text(g,label,x+10,top+53,cw-10,17,10,Muted);
                Text(g,Num(count),x,top+71,inline ? cw*.48 : cw,22,17,Ink,true);
                if (inline) Delta(g,x+cw*.49,top+73,cw*.51,change,quality);
            }
            Component(bx,l.Automatic,m.AutomaticModifications,d.AutomaticModifications,q?.AutomaticModifications,Teal);
            Component(bx+(bw+12)/2,l.Manual,m.ManualModifications,d.ManualModifications,q?.ManualModifications,Amber);

            const double chartY=199, chartH=218, chartW=541;
            DrawChart(g,series,left,chartY,chartW,chartH);
            var rail=left+chartW+10; var rw=left+width-rail;
            var cards = new[]{
                (l.Visits,Num(m.Visits),d.Visits,q?.Visits,Glyph.Visits,Violet,PaleViolet),
                (l.Median,Time(m.MedianSeconds),d.MedianSeconds,q?.MedianSeconds,Glyph.Clock,Blue,PaleBlue),
                (l.Swaps,Num(m.Swaps),d.Swaps,q?.Swaps,Glyph.Swap,Teal,PaleTeal),
                (l.Corrections,Num(m.Corrections),d.Corrections,q?.Corrections,Glyph.Correction,Amber,PaleAmber)
            };
            for (var i=0;i<cards.Length;i++)
            {
                var (label,value,delta,quality,id,color,tint)=cards[i];
                var y=chartY+i*56;
                Box(g,rail,y,rw,50,10,XColors.White,Soft);
                Icon(g,id,rail+10,y+13,color,tint);
                Text(g,label,rail+43,y+4,rw-52,15,10,Muted);
                Text(g,value,rail+43,y+18,inline ? rw-123 : rw-54,27,20,Ink,true);
                if (inline) Delta(g,rail+rw-78,y+20,67,delta,quality);
            }

            Outcomes(g, m, left, 426, width);
            var range = new[]{(l.Minimum,Time(m.MinSeconds),Glyph.Min), (l.Maximum,Time(m.MaxSeconds),Glyph.Max),
                (l.Sessions,Num(m.MeasuredSessions),Glyph.Sessions)};
            Box(g,left,496,width,45,11,Wash);
            for (var i=0;i<range.Length;i++)
            {
                var cell=width/3; var x=left+i*cell; var (label,value,id)=range[i];
                if (i>0) g.DrawLine(P(Soft),x,504,x,533);
                Icon(g,id,x+12,506,Muted,XColors.White);
                Text(g,label,x+45,499,cell-55,14,9.8,Muted);
                Text(g,value,x+45,513,cell-55,22,17,Ink,true);
            }
            Text(g, l.Method, left, 543, width, 12, 8.8, Muted);
            var note = l.Missing + (inline && IsRecorded(q) ? "   ·   " + Recorded : "   ·   " + l.Duration);
            Text(g, note, left, 555, width, 12, 8.8, Muted);
            Footer(g,page);
        }

        private void Trend(AppActivityComparisonDto c)
        {
            var page = Page(true);
            using var g = XGraphics.FromPdfPage(page);
            var heading = data.Period=="all" ? Recent : L("Matched periods","Porównanie dopasowanych okresów","Зіставні періоди");
            Header(g,page,heading,l.Title,Span(c.FromUtc,c.ToUtc),l.Previous+": "+Span(c.PreviousFromUtc,c.PreviousToUtc));
            var w=page.Width.Point-2*Margin;
            Box(g,Margin,92,w,46,9,PaleBlue);
            Icon(g,Glyph.Chart,Margin+10,103,Blue,XColors.White);
            Text(g,L("Values and changes below refer only to these two windows, not to the full reporting period.",
                "Wartości i zmiany poniżej dotyczą wyłącznie porównywanych okresów, nie całego zakresu raportu.",
                "Значення й відсотки нижче стосуються лише зіставлених періодів, а не всього звіту."),
                Margin+43,100,w-55,28,12,Ink);
            var (m,d,q)=(c.Metrics,c.ChangePercent,c.Quality);
            var left=new[]{(l.Active,Time(m.TotalSeconds),d.TotalSeconds,q.TotalSeconds,Glyph.Clock),
                (l.Visits,Num(m.Visits),d.Visits,q.Visits,Glyph.Visits),
                (l.Median,Time(m.MedianSeconds),d.MedianSeconds,q.MedianSeconds,Glyph.Clock),
                (l.Swaps,Num(m.Swaps),d.Swaps,q.Swaps,Glyph.Swap),
                (l.Corrections,Num(m.Corrections),d.Corrections,q.Corrections,Glyph.Correction)};
            var right=new[]{(l.Changes,Num(m.ScheduleModifications),d.ScheduleModifications,q.ScheduleModifications,Glyph.Calendar),
                (l.Automatic,Num(m.AutomaticModifications),d.AutomaticModifications,q.AutomaticModifications,Glyph.Chart),
                (l.Manual,Num(m.ManualModifications),d.ManualModifications,q.ManualModifications,Glyph.Correction)};
            void Panel(double x, string title, (string,string,double?,string?,Glyph)[] rows, XColor color, XColor tint)
            {
                var pw=(w-12)/2;
                Box(g,x,150,pw,279,12,XColors.White,Soft);
                Text(g,title,x+14,158,pw-28,25,16,Ink,true);
                for (var i=0;i<rows.Length;i++)
                {
                    var (label,value,v,qual,id)=rows[i];
                    var y=190+i*47;
                    g.DrawLine(P(Soft),x+14,y-4,x+pw-14,y-4);
                    Icon(g,id,x+14,y+11,color,tint);
                    Text(g,label,x+48,y+1,pw-66,17,10,Muted);
                    Text(g,value,x+48,y+17,pw-170,25,18,Ink,true);
                    Delta(g,x+pw-95,y+17,80,v,qual);
                }
            }
            Panel(Margin,l.Title,left,Violet,PaleViolet);
            Panel(Margin+(w+12)/2,l.Changes,right,Teal,PaleTeal);
            Outcomes(g, m, Margin, 440, w);
            Text(g,Compared+"    ·    "+l.Missing, Margin,512,w,19,10,Muted);
            if(IsRecorded(q)) Text(g,Recorded,Margin,530,w,18,10,Muted);
            Footer(g,page);
        }
    }
}
