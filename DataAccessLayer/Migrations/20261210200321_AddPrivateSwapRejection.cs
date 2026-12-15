using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace DataAccessLayer.Migrations;

public partial class AddPrivateSwapRejection : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<DateTime>(
            name: "rejected_at_utc",
            table: "shift_swap_request",
            type: "TEXT",
            nullable: true);

        migrationBuilder.AddColumn<int>(
            name: "rejected_by_employee_id",
            table: "shift_swap_request",
            type: "INTEGER",
            nullable: true);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(name: "rejected_at_utc", table: "shift_swap_request");
        migrationBuilder.DropColumn(name: "rejected_by_employee_id", table: "shift_swap_request");
    }
}
