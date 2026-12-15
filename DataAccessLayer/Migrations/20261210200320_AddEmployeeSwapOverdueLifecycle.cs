using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace DataAccessLayer.Migrations
{
    /// <inheritdoc />
    public partial class AddEmployeeSwapOverdueLifecycle : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.AddColumn<string>(
                name: "auto_cancel_at_utc",
                table: "shift_swap_request",
                type: "TEXT",
                nullable: true);

            migrationBuilder.AddColumn<string>(
                name: "cancellation_reason",
                table: "shift_swap_request",
                type: "TEXT",
                maxLength: 64,
                nullable: true);

            migrationBuilder.AddColumn<string>(
                name: "overdue_notified_at_utc",
                table: "shift_swap_request",
                type: "TEXT",
                nullable: true);

            migrationBuilder.AddColumn<string>(
                name: "swap_lifecycle_activated_at_utc",
                table: "employment_contract_settings",
                type: "TEXT",
                nullable: true);
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.Sql("ALTER TABLE shift_swap_request DROP COLUMN auto_cancel_at_utc;");
            migrationBuilder.Sql("ALTER TABLE shift_swap_request DROP COLUMN cancellation_reason;");
            migrationBuilder.Sql("ALTER TABLE shift_swap_request DROP COLUMN overdue_notified_at_utc;");
            migrationBuilder.Sql("ALTER TABLE employment_contract_settings DROP COLUMN swap_lifecycle_activated_at_utc;");
        }
    }
}
