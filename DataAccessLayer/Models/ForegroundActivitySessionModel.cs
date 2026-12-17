using System.ComponentModel.DataAnnotations.Schema;
using Microsoft.EntityFrameworkCore;

namespace DataAccessLayer.Models;

[Table("foreground_activity_session")]
[PrimaryKey(nameof(ActorRole), nameof(ActorId), nameof(StartedUnix))]
[Index(nameof(StartedUnix), Name = "ix_foreground_activity_started")]
public sealed class ForegroundActivitySessionModel
{
    [Column("actor_role")]
    public string ActorRole { get; set; } = string.Empty;

    [Column("actor_id")]
    public int ActorId { get; set; }

    [Column("started_unix")]
    public long StartedUnix { get; set; }

    [Column("last_unix")]
    public long LastUnix { get; set; }

    [Column("is_closed")]
    public bool IsClosed { get; set; }
}
