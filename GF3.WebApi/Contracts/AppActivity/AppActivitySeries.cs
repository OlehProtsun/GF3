namespace WebApi.Contracts.AppActivity;

[Flags]
public enum AppActivitySeries
{
    None = 0,
    Visits = 1,
    MedianSession = 2,
    Swaps = 4,
    Corrections = 8,
    All = Visits | MedianSession | Swaps | Corrections,
}
