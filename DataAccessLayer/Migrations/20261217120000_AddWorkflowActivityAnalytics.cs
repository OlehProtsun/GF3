using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261217120000_AddWorkflowActivityAnalytics")]
public sealed class AddWorkflowActivityAnalytics : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<int>("actor_manager_id", "workflow_log_entry", type: "INTEGER", nullable: true);
        migrationBuilder.CreateIndex("ix_workflow_log_action_time", "workflow_log_entry", new[] { "action", "occurred_at_utc" });

        migrationBuilder.CreateTable(
            name: "foreground_activity_session",
            columns: table => new
            {
                actor_role = table.Column<string>(type: "TEXT", maxLength: 32, nullable: false),
                actor_id = table.Column<int>(type: "INTEGER", nullable: false),
                started_unix = table.Column<long>(type: "INTEGER", nullable: false),
                last_unix = table.Column<long>(type: "INTEGER", nullable: false),
                is_closed = table.Column<bool>(type: "INTEGER", nullable: false),
            },
            constraints: table => table.PrimaryKey("PK_foreground_activity_session",
                row => new { row.actor_role, row.actor_id, row.started_unix }));
        migrationBuilder.CreateIndex("ix_foreground_activity_started", "foreground_activity_session", "started_unix");
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable("foreground_activity_session");
        migrationBuilder.DropIndex("ix_workflow_log_action_time", "workflow_log_entry");
        // This migration has no generated target model for EF's table-rebuild path.
        // After removing the dependent index, SQLite can drop this standalone column directly.
        migrationBuilder.Sql("""ALTER TABLE "workflow_log_entry" DROP COLUMN "actor_manager_id";""");
    }
}
