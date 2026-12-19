using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261219160000_AddEmployeeHeroThemes")]
public sealed class AddEmployeeHeroThemes : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder) =>
        migrationBuilder.CreateTable(
            name: "employee_hero_theme",
            columns: table => new
            {
                account_id = table.Column<int>(type: "INTEGER", nullable: false),
                theme_id = table.Column<string>(type: "TEXT", maxLength: 7, nullable: false),
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_employee_hero_theme", row => row.account_id);
                table.ForeignKey("FK_employee_hero_theme_employee_account_account_id", row => row.account_id,
                    "employee_account", "id", onDelete: ReferentialAction.Cascade);
            });

    protected override void Down(MigrationBuilder migrationBuilder) =>
        migrationBuilder.DropTable(name: "employee_hero_theme");
}
