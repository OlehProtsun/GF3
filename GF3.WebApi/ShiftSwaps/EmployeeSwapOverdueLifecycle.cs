using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using Microsoft.EntityFrameworkCore;

namespace WebApi.ShiftSwaps;

public sealed class EmployeeSwapOverdueLifecycle(
    AppDbContext db,
    ShiftSwapExecutionService execution,
    TimeProvider timeProvider,
    ILogger<EmployeeSwapOverdueLifecycle>? logger = null)
{
    private const int BatchSize = 100;
    internal static Task<bool> IsActiveAsync(AppDbContext db, CancellationToken ct)
        => db.EmploymentContractSettings.AnyAsync(row =>
            row.Id == EmploymentContractSettingsModel.SingletonId && row.SwapLifecycleActivatedAtUtc != null, ct);

    public async Task InitializeAsync(CancellationToken ct)
    {
        if (await IsActiveAsync(db, ct)) return;
        // SQLite enters an immediate writer transaction before recording the activation or selecting old offers.
        await using var tx = await db.Database.BeginTransactionAsync(ct);
        if (await IsActiveAsync(db, ct)) return;

        var now = timeProvider.GetUtcNow();
        var occurredAt = now.UtcDateTime;
        var deadline = EmployeeSwapDeadlines.RolloutDeadline(now);
        var day = DayKey(EmployeeSwapDeadlines.WarsawDate(now));
        var initialized = await OverdueOffers(day).ExecuteUpdateAsync(setters => setters
            .SetProperty(x => x.AutoCancelAtUtc, deadline)
            .SetProperty(x => x.OverdueNotifiedAtUtc, occurredAt), ct);
        var changed = await db.EmploymentContractSettings
            .Where(x => x.Id == EmploymentContractSettingsModel.SingletonId && x.SwapLifecycleActivatedAtUtc == null)
            .ExecuteUpdateAsync(setters => setters.SetProperty(x => x.SwapLifecycleActivatedAtUtc, occurredAt), ct);
        if (changed != 1)
            throw new InvalidOperationException("The employee swap rollout requires the employment contract settings singleton.");
        await tx.CommitAsync(ct);
        logger?.LogInformation("Employee swap overdue lifecycle activated at {ActivatedAtUtc}; extended {OfferCount} existing offers.",
            occurredAt, initialized);
    }

    public async Task ScanAsync(CancellationToken ct)
    {
        if (!await IsActiveAsync(db, ct)) return;
        var now = timeProvider.GetUtcNow();
        var current = now.UtcDateTime;
        var today = EmployeeSwapDeadlines.WarsawDate(now);
        var day = DayKey(today);
        var ordinaryDueDay = DayKey(DateOnly.FromDayNumber(Math.Max(0, today.DayNumber - 8)));
        var lastId = 0;
        while (true)
        {
            var ids = await OverdueOffers(day).Where(x => x.Id > lastId &&
                    (x.OverdueNotifiedAtUtc == null ||
                        (x.AutoCancelAtUtc == null || x.AutoCancelAtUtc <= current) &&
                        x.Schedule.Year * 10000 + x.Schedule.Month * 100 + x.ScheduleSlot!.DayOfMonth <= ordinaryDueDay))
                .OrderBy(x => x.Id).Select(x => x.Id).Take(BatchSize).ToArrayAsync(ct);
            if (ids.Length == 0) return;
            foreach (var id in ids)
            {
                ct.ThrowIfCancellationRequested();
                try
                {
                    await execution.ProcessOverdueAsync(id, ct);
                }
                catch (Exception exception) when (!ct.IsCancellationRequested)
                {
                    logger?.LogWarning(exception, "Overdue lifecycle could not process employee swap {ShiftSwapId}; the next scan will retry.", id);
                }
                finally
                {
                    db.ChangeTracker.Clear();
                }
            }
            lastId = ids[^1];
            if (ids.Length < BatchSize) return;
        }
    }

    private static int DayKey(DateOnly date) => date.Year * 10000 + date.Month * 100 + date.Day;

    private IQueryable<ShiftSwapRequestModel> OverdueOffers(int beforeDay)
        => db.ShiftSwapRequests.Where(x => x.Status == ShiftSwapStatus.Open && x.Visibility == ShiftSwapVisibility.Public && !x.IsManagerCreated &&
            x.FromEmployeeId > 0 && x.FromEmployee != null && !x.FromEmployee.IsDeleted &&
            x.ScheduleSlot != null && x.ScheduleSlot.ScheduleId == x.ScheduleId &&
            x.Schedule.Year >= 1 && x.Schedule.Year <= 9999 &&
            x.Schedule.Month >= 1 && x.Schedule.Month <= 12 && x.ScheduleSlot.DayOfMonth >= 1 &&
            x.ScheduleSlot.DayOfMonth <= (x.Schedule.Month == 2
                ? (x.Schedule.Year % 4 == 0 && (x.Schedule.Year % 100 != 0 || x.Schedule.Year % 400 == 0) ? 29 : 28)
                : x.Schedule.Month == 4 || x.Schedule.Month == 6 || x.Schedule.Month == 9 || x.Schedule.Month == 11 ? 30 : 31) &&
            (x.Schedule.Year * 10000 + x.Schedule.Month * 100 + x.ScheduleSlot.DayOfMonth) < beforeDay);
}
