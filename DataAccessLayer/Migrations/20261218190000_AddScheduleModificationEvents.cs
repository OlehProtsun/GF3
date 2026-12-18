using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261218190000_AddScheduleModificationEvents")]
public sealed class AddScheduleModificationEvents : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.Sql("""
            CREATE TABLE schedule_modification_event (
                operation_id TEXT PRIMARY KEY NOT NULL,
                occurred_unix INTEGER NOT NULL,
                automatic_count INTEGER NOT NULL,
                manual_count INTEGER NOT NULL
            );
            CREATE INDEX ix_schedule_modification_time ON schedule_modification_event(occurred_unix);
            CREATE TABLE schedule_modification_coverage (
                id INTEGER PRIMARY KEY NOT NULL,
                started_unix INTEGER NOT NULL,
                receipt_epoch INTEGER NOT NULL DEFAULT 0,
                workflow_complete_from_unix INTEGER NULL
            );
            INSERT INTO schedule_modification_coverage(id, started_unix, workflow_complete_from_unix)
            SELECT 1, unixepoch(), CASE WHEN NOT EXISTS (
                SELECT 1 FROM workflow_log_settings WHERE id = 1 AND (is_enabled = 0 OR audience <> 'all')
            ) THEN unixepoch() END;
            """);
    }
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable("schedule_modification_event");
        migrationBuilder.DropTable("schedule_modification_coverage");
    }
}
