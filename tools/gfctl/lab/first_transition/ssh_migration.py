"""One isolated real EF successor; never written into a shipping APP or a production branch."""
import os
from pathlib import Path
import prepare_images as p

MID="20261227120000_AddSshDailyLabNote"
TABLE="communication_message"
COLUMN="gfctl_disposable_note"
CS="""using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

public partial class AddSshDailyLabNote : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "gfctl_disposable_note",
            table: "communication_message",
            type: "TEXT",
            nullable: true);
    }
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(name: "gfctl_disposable_note", table: "communication_message");
    }
}
"""
# EF loads MigrationId from the designer's attribute, exactly as with a generated pair.
DESIGNER="""using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace DataAccessLayer.Migrations;

[DbContext(typeof(AppDbContext))]
[Migration("20261227120000_AddSshDailyLabNote")]
public partial class AddSshDailyLabNote { }
"""
def corrected(repo,first,where):
    p.check_host();p.need(not where.exists() and p.h(first),"unreviewed isolated corrected successor")
    p.cmd("git","-c","safe.directory="+str(repo),"-C",repo,"worktree","add","--detach",where,first)
    files={"DataAccessLayer/Migrations/"+MID+suffix:text for suffix,text in ((".cs",CS),(".Designer.cs",DESIGNER))}
    for rel,text in files.items():
        dest=where/rel
        p.need(dest.parent.is_dir() and not dest.parent.is_symlink() and not os.path.lexists(dest),"foreign migration in disposable worktree")
        with dest.open("x",encoding="utf-8",newline="\n") as f:f.write(text)
    cmd=("git","-c","safe.directory="+str(where),"-C",where,"-c","core.hooksPath=/dev/null")
    p.cmd(*cmd,"add","--",*files)
    env={**os.environ,"GIT_AUTHOR_DATE":"2026-12-27T09:00:00Z","GIT_COMMITTER_DATE":"2026-12-27T09:00:00Z"}
    p.cmd(*cmd,"-c","user.name=GF3 Isolated LAB","-c","user.email=lab@example.invalid","commit","--no-gpg-sign","-m","Exercise one compatible EF migration in the disposable corrected candidate",env=env)
    target=p.git(where,"rev-parse","HEAD")
    p.need(p.git(where,"rev-parse",target+"^")==first and p.git(where,"diff","--name-status","--no-renames",first,target).splitlines()==["A\t"+k for k in sorted(files)]
           and p.git(where,"status","--porcelain")=="" and all((where/k).read_text()==v for k,v in files.items()),"wrong corrected synthetic migration")
    return target
