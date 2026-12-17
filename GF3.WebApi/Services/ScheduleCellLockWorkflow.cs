using BusinessLogicLayer.Services.Export;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore;

namespace WebApi.Services;

internal static class ScheduleCellLockWorkflow
{
    internal static async Task ClearSupersededTextAsync(AppDbContext db, ScheduleModel schedule, int day,
        int incomingEmployee, int? outgoingEmployee, CancellationToken ct)
    {
        if (string.IsNullOrEmpty(schedule.Note)) return;
        var cells = await db.ScheduleCellLocks.AsNoTracking().Where(cell => cell.ScheduleId == schedule.Id &&
            cell.DayOfMonth == day && (cell.EmployeeId == incomingEmployee || cell.EmployeeId == outgoingEmployee))
            .Select(cell => cell.EmployeeId).ToListAsync(ct);
        schedule.Note = GraphNoteSqlExportBuilder.RemoveTextCellOverrides(schedule.Note,
            cells.Select(employeeId => (employeeId, day)).ToHashSet());
    }
}
