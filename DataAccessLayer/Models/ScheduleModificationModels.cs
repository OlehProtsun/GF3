using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;
using Microsoft.EntityFrameworkCore;

namespace DataAccessLayer.Models;

// Analytics retains only totals for a committed operation, never assignments or identity.
[Table("schedule_modification_event")]
[Index(nameof(OccurredUnix), Name = "ix_schedule_modification_time")]
public sealed class ScheduleModificationEvent
{
    [Key, Column("operation_id")] public string OperationId { get; set; } = null!;
    [Column("occurred_unix")] public long OccurredUnix { get; set; }
    [Column("automatic_count")] public int AutomaticCount { get; set; }
    [Column("manual_count")] public int ManualCount { get; set; }
}

[Table("schedule_modification_coverage")]
public sealed class ScheduleModificationCoverage
{
    [Key, DatabaseGenerated(DatabaseGeneratedOption.None), Column("id")] public int Id { get; set; } = 1;
    [Column("started_unix")] public long StartedUnix { get; set; }
    // Rotated on analytics purges so deleting an event never revives a previously consumed proof.
    [Column("receipt_epoch")] public long ReceiptEpoch { get; set; }
    [Column("workflow_complete_from_unix")] public long? WorkflowCompleteFromUnix { get; set; }
}
