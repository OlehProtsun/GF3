using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore;

namespace DataAccessLayer.Administration;

/// <summary>Diff the assigned intervals in an employee/day cell, never row ids, order or presentation.</summary>
public static class ScheduleModificationAudit
{
    public readonly record struct Cell(int ScheduleId, int EmployeeId, int Day);
    public sealed record Assignment(int ScheduleId, int EmployeeId, int Day, string FromTime, string ToTime);

    public static Dictionary<Cell, string> Cells(IEnumerable<Assignment> rows) => rows
        .GroupBy(s => new Cell(s.ScheduleId, s.EmployeeId, s.Day))
        .ToDictionary(g => g.Key, g => string.Join(';', g.Select(s => $"{s.FromTime}-{s.ToTime}").Order(StringComparer.Ordinal)));

    public static async Task<Dictionary<Cell, string>> ReadAsync(AppDbContext db, int[] ids, CancellationToken ct)
        => Cells(await db.ScheduleSlots.AsNoTracking().Where(s => ids.Contains(s.ScheduleId) && s.EmployeeId != null)
            .Select(s => new Assignment(s.ScheduleId, s.EmployeeId!.Value, s.DayOfMonth, s.FromTime, s.ToTime)).ToListAsync(ct));

    // The existing controller/service transaction also owns these inserts. Rollback must undo both.
    public static async Task RecordAsync(AppDbContext db, int[] ids, Dictionary<Cell, string> before,
        bool automatic, string actorRole, CancellationToken ct, string? operationId = null,
        Func<Cell, string?, string?, bool>? fromPreview = null)
    {
        if (db.Database.CurrentTransaction is null) throw new InvalidOperationException("Schedule audit requires the assignment transaction.");
        var settings = await db.WorkflowLogSettings.AsNoTracking().SingleOrDefaultAsync(s => s.Id == 1, ct);
        if (settings is { IsEnabled: false } ||
            (settings?.Audience == WorkflowLogSettingsModel.EmployeesAudience && actorRole != "employee") ||
            (settings?.Audience == WorkflowLogSettingsModel.ManagersAudience && actorRole != "manager")) return;

        if (operationId is not null && await db.ScheduleModificationEvents.AnyAsync(e => e.OperationId == operationId, ct))
        {
            if (fromPreview is null) return; // A redelivery of a known system operation.
            // A consumed preview cannot lend its origin to subsequent real edits.
            fromPreview = null;
            operationId = null;
        }
        var after = await ReadAsync(db, ids, ct);
        int auto = 0, manual = 0;
        foreach (var cell in before.Keys.Union(after.Keys))
        {
            var oldValue = before.GetValueOrDefault(cell);
            var newValue = after.GetValueOrDefault(cell);
            if (oldValue == newValue) continue;
            if (automatic || fromPreview?.Invoke(cell, oldValue, newValue) == true) auto++;
            else manual++;
        }
        if (auto + manual == 0) return;
        var now = db.AnalyticsUnixNow;
        long? floor = settings is null || settings.Audience == WorkflowLogSettingsModel.AllAudience ? now : null;
        await db.Database.ExecuteSqlInterpolatedAsync(
            $"INSERT OR IGNORE INTO schedule_modification_coverage(id, started_unix, workflow_complete_from_unix,receipt_epoch) VALUES(1,{now},{floor},0)", ct);
        var key = operationId ?? Guid.NewGuid().ToString("N");
        await db.Database.ExecuteSqlInterpolatedAsync(
            $"INSERT INTO schedule_modification_event(operation_id,occurred_unix,automatic_count,manual_count) VALUES({key},{now},{auto},{manual})", ct);
    }

    public static Task<long> ReceiptEpochAsync(AppDbContext db, CancellationToken ct) =>
        db.ScheduleModificationCoverage.AsNoTracking().Where(s => s.Id == 1).Select(s => s.ReceiptEpoch).SingleOrDefaultAsync(ct);

    public static Task<int> InvalidateCoverageAsync(AppDbContext db, long now, bool? fullyEnabled, CancellationToken ct, bool purgeProofs = false)
    {
        // Conservative floor: never claim complete comparison windows across policy changes/deletions.
        return db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO schedule_modification_coverage(id, started_unix, workflow_complete_from_unix, receipt_epoch)
            VALUES(1, {now}, CASE WHEN {fullyEnabled} = 1 THEN {now} ELSE NULL END, CASE WHEN {purgeProofs} THEN 1 ELSE 0 END)
            ON CONFLICT(id) DO UPDATE SET started_unix = MAX(started_unix, excluded.started_unix),
            receipt_epoch = receipt_epoch + excluded.receipt_epoch,
            workflow_complete_from_unix = CASE WHEN {fullyEnabled} = 0 THEN NULL
                WHEN {fullyEnabled} = 1 OR workflow_complete_from_unix IS NOT NULL THEN MAX(COALESCE(workflow_complete_from_unix, 0), {now}) ELSE NULL END
            """, ct);
    }
}
