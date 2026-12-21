// Disposable GF3 R4 release qualification only. Do not merge into PROD2.
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261221161000_GfctlR4LabCanaryNote")]
public sealed class GfctlR4LabCanaryNote : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder) =>
        migrationBuilder.AddColumn<string>(
            name: "lab_note",
            table: "gfctl_r4_lab_canary",
            type: "TEXT",
            nullable: true);

    protected override void Down(MigrationBuilder migrationBuilder) =>
        migrationBuilder.DropColumn(name: "lab_note", table: "gfctl_r4_lab_canary");
}
