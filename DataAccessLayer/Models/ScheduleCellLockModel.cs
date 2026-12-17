using System.ComponentModel.DataAnnotations.Schema;

namespace DataAccessLayer.Models;

[Table("schedule_cell_lock")]
public sealed class ScheduleCellLockModel
{
    [Column("schedule_id")]
    public int ScheduleId { get; set; }
    public ScheduleModel Schedule { get; set; } = null!;

    [Column("employee_id")]
    public int EmployeeId { get; set; }
    public EmployeeModel Employee { get; set; } = null!;

    [Column("day_of_month")]
    public int DayOfMonth { get; set; }
}
