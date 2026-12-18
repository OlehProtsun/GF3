namespace WebApi.Services;

public sealed partial class AppActivityPdfRenderer
{
    private sealed record Copy(string Title, string Period, string Previous, string Visits, string Median,
        string Swaps, string Corrections, string Active, string Sessions, string Minimum, string Maximum,
        string Changes, string Automatic, string Manual, string Coverage, string Range, string Interval,
        string Series, string Method, string Missing, string Partial, string Duration, string NoSeries);

    private static Copy Labels(string locale) => locale switch
    {
        "pl" => new("Aktywność w aplikacji", "Okres raportu", "Okres porównawczy", "Wizyty", "Mediana sesji",
            "Akcje zamian", "Akcje korekt", "Łączny czas aktywny", "Zmierzone sesje", "Najkrótsza sesja",
            "Najdłuższa sesja", "Zmiany w grafiku", "Automatyczne", "Ręczne", "Dane dostępne od",
            "Zakres sesji", "Początek przedziału", "Aktywność w czasie",
            "Czas obejmuje tylko zmierzone, zakończone fragmenty aktywności, według początku sesji.",
            "— brak danych lub porównania", "Niepełne pokrycie wybranego okresu.", "Czas: h:mm:ss.",
            "Brak zarejestrowanych przedziałów."),
        "uk" => new("Активність у застосунку", "Звітний період", "Період порівняння", "Відвідування", "Медіана сесії",
            "Дії з обмінами", "Дії з коректами", "Загальний активний час", "Виміряні сесії", "Найкоротша сесія",
            "Найдовша сесія", "Зміни графіка", "Автоматичні", "Ручні", "Дані доступні з",
            "Діапазон сесій", "Початок інтервалу", "Активність у часі",
            "Час охоплює лише виміряні завершені фрагменти активності за початком сесії.",
            "— немає даних або порівняння", "Неповне покриття вибраного періоду.", "Час: год:хв:с.",
            "Немає записаних інтервалів."),
        _ => new("App activity", "Reporting period", "Comparison period", "Visits", "Median session",
            "Swap actions", "Correction actions", "Total active time", "Measured sessions", "Shortest session",
            "Longest session", "Schedule modifications", "Automatic", "Manual", "Data available since",
            "Session range", "Interval start", "Activity over time",
            "Time includes qualified, completed foreground fragments, attributed to the start of each session.",
            "— no measurement or comparison", "Partial coverage of the selected period.", "Duration: h:mm:ss.",
            "No intervals recorded.")
    };

}
