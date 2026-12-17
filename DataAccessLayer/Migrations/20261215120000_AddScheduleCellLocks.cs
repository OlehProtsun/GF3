using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261215120000_AddScheduleCellLocks")]
public sealed class AddScheduleCellLocks : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "schedule_cell_lock",
            columns: table => new
            {
                schedule_id = table.Column<int>(type: "INTEGER", nullable: false),
                employee_id = table.Column<int>(type: "INTEGER", nullable: false),
                day_of_month = table.Column<int>(type: "INTEGER", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_schedule_cell_lock", cell => new { cell.schedule_id, cell.employee_id, cell.day_of_month });
                table.CheckConstraint("ck_schedule_cell_lock_dom", "day_of_month BETWEEN 1 AND 31");
                table.ForeignKey("FK_schedule_cell_lock_schedule_schedule_id", cell => cell.schedule_id,
                    "schedule", "id", onDelete: ReferentialAction.Cascade);
                table.ForeignKey("FK_schedule_cell_lock_employee_employee_id", cell => cell.employee_id,
                    "employee", "id", onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateIndex("IX_schedule_cell_lock_employee_id", "schedule_cell_lock", "employee_id");
    }

    protected override void Down(MigrationBuilder migrationBuilder) => migrationBuilder.DropTable("schedule_cell_lock");
}
