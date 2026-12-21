// Disposable GF3 R4 release qualification only. Do not merge into PROD2.
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261221160000_GfctlR4LabCanaryTable")]
public sealed class GfctlR4LabCanaryTable : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder) =>
        migrationBuilder.CreateTable(
            name: "gfctl_r4_lab_canary",
            columns: table => new
            {
                id = table.Column<int>(type: "INTEGER", nullable: false)
            },
            constraints: table => table.PrimaryKey("PK_gfctl_r4_lab_canary", row => row.id));

    protected override void Down(MigrationBuilder migrationBuilder) =>
        migrationBuilder.DropTable(name: "gfctl_r4_lab_canary");
}
