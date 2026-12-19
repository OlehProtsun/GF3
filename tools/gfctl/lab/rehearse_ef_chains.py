"""Compile a disposable EF assembly with 100 new migrations; no production migration is added.

Supply the synthetic fixture directory produced by DatabaseMigrationStartupTests with
GF3_EXPORT_RELEASE_BASELINE_DIRECTORY, and the two independent pinned EF descriptors
produced by export_historical_ef.py. The project is created and removed in scratch_root.
No Docker, network target, account data, delivery adapters or service startup is used.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import shutil
import sys
import tempfile
from contextlib import closing
from xml.sax.saxutils import escape

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"tools/gfctl"))
from gfctl.core import migrations as m


def mid(i):
    return f"20991201{i:06}_GfctlLab{i:03}"


def classes():
    rows=[]
    for i in range(1,101):
        if i%3==1:
            op=f'b.AddColumn<string>(name:"lab_note_{i}",table:"employee_account",type:"TEXT",nullable:true)'
        elif i%3==2:
            op=(f'b.CreateTable(name:"lab_table_{i}", columns:t => new {{ id=t.Column<int>(type:"INTEGER",nullable:false) }},'
                f' constraints:t => t.PrimaryKey("PK_lab_table_{i}",v => v.id))')
        else:
            op=f'b.CreateIndex(name:"IX_lab_{i}",table:"employee_account",column:"lab_note_{i-2}")'
        rows.append(f'''[DbContext(typeof(AppDbContext))][Migration("{mid(i)}")]
public sealed class Synthetic{i:03} : Migration {{
    protected override void Up(MigrationBuilder b) => {op};
    protected override void Down(MigrationBuilder b) => throw new NotSupportedException("Forward-only lab fixture");
}}''')
    return "\n".join(rows)


MAIN = '''using System.Text.Json;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using Microsoft.Data.Sqlite;
using WebApi.Infrastructure;

if (args is not ["describe"] && args is not ["apply",_,_] && args is not ["hero",_]) throw new ArgumentException();
string cs = "Data Source=:memory:";
if (args[0]!="describe")
{
    string root=Path.GetFullPath(Environment.GetEnvironmentVariable("GFCTL_GENERATED_LAB_DIRECTORY") ?? throw new ArgumentException());
    string file=Path.GetFullPath(args[1]);
    if (Path.GetDirectoryName(file)!=root || !File.Exists(file) || !Path.GetFileName(file).StartsWith("synthetic-prefix-"))
        throw new InvalidOperationException("Refusing any path other than the synthetic temporary fixture.");
    cs = new SqliteConnectionStringBuilder {DataSource=file,Mode=SqliteOpenMode.ReadWrite,Pooling=false}.ToString();
}
if (args[0]=="hero")
{
    using var real = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite(cs).Options);
    await real.GetService<IMigrator>().MigrateAsync("20261219160000_AddEmployeeHeroThemes");
    return;
}
using var db = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite(cs,
    o=> o.MigrationsAssembly("GfctlGeneratedLab")).Options);
if (args[0]=="describe") Console.WriteLine(JsonSerializer.Serialize(GfctlEfCatalog.Describe(db)));
else await db.GetService<IMigrator>().MigrateAsync(args[2]);
'''


def copy_snapshot(src,dest):
    with closing(sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)) as a, closing(sqlite3.connect(dest)) as b:
        a.backup(b)


def run(fixture, base_json, hero_json, scratch_root):
    fixture=fixture.resolve(strict=True)
    b,h=[json.loads(p.read_text("utf-8-sig")) for p in (base_json,hero_json)]
    receipt=json.loads((ROOT/"tools/gfctl/lab/fixtures/hero-history-v1.json").read_text("utf8"))
    if m.pinned_prefix(h,receipt)!=h or h["migrations"][:-1]!=b["migrations"]:
        raise ValueError("Pinned descriptors disagree; refusing generated chain test")
    def hashes(directory):
        files = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.iterdir()}
        if not files: raise ValueError("Missing synthetic media")
        return files
    with tempfile.TemporaryDirectory(dir=scratch_root,prefix="gfctl-synthetic-chain-") as tmp:
        work=Path(tmp).resolve()
        cache=Path(os.environ.get("NUGET_PACKAGES",Path.home()/".nuget"/"packages")).resolve(strict=True)
        reference=escape(str(ROOT/"GF3.WebApi/WebApi.csproj"))
        (work/"GfctlGeneratedLab.csproj").write_text(f'''<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>
        <TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>
        <Nullable>enable</Nullable><OutputType>Exe</OutputType></PropertyGroup><ItemGroup>
        <ProjectReference Include="{reference}" /></ItemGroup></Project>''',"utf8")
        (work/"Program.cs").write_text(MAIN+classes(),"utf8")
        env=dict(os.environ,GFCTL_GENERATED_LAB_DIRECTORY=str(work))
        def execute(args,**kw):
            return subprocess.run(args,cwd=work,check=True,env=env,timeout=240,**kw)
        # Do not contend with another local testhost's bin/obj or overwrite its build.
        artifacts=work/"isolated-artifacts"
        execute(["dotnet","restore","--artifacts-path",str(artifacts),"--source",str(cache),"-p:NuGetAudit=false","-v:q"])
        execute(["dotnet","build","--no-restore","--artifacts-path",str(artifacts),"-c","Release","-p:SkipFrontendBuild=true","-v:q"])
        program=["dotnet",str(artifacts/"bin/GfctlGeneratedLab/release/GfctlGeneratedLab.dll")]
        c=json.loads(execute([*program,"describe"],stdout=subprocess.PIPE).stdout)
        if [x["id"] for x in c["migrations"]]!=[mid(i) for i in range(1,101)]: raise ValueError("Bad generated assembly")
        def cat(n):
            return b if n==89 else {**h,"migrations":h["migrations"]+c["migrations"][:n-90]}
        data={89:fixture/"SQLite.db",90:work/"synthetic-prefix-90.sqlite"}
        media={89:fixture/"communication-gifs",90:work/"media-90"}
        shutil.copytree(media[89],media[90])
        copy_snapshot(data[89],data[90])
        execute([*program,"hero",str(data[90])])
        # Native EF fixture exporter independently generated this exact target.
        with closing(m._open(fixture/"prefixes/prefix-1.db")) as independent, closing(m._open(data[90])) as actual:
            if m.schema_stamp(independent) != m.schema_stamp(actual): raise ValueError("Historic target schema disagrees")
        prev=90
        for n in (91,92,102,152,190):
            data[n]=work/f"synthetic-prefix-{n}.sqlite"
            media[n]=work/f"media-{n}"
            shutil.copytree(media[prev],media[n])
            copy_snapshot(data[prev],data[n])
            execute([*program,"apply",str(data[n]),mid(n-90)])
            prev=n
        for start,end in ((89,90),(90,91),(91,92),(89,92),(92,102),(102,152),(90,190),(190,190)):
            with closing(m._open(data[start])) as db: stamp=m.schema_stamp(db)
            if start in (89,90) and stamp!=receipt["historicalBaseSchema" if start==89 else "schema"]:
                raise ValueError("Historical baseline schema does not match independent pinned receipt")
            e=m.verify_rehearsal(cat(start),cat(end),data[start],data[end],baseline_schema=stamp,
                                 before_media=hashes(media[start]),after_media=hashes(media[end]),scratch_root=work,timeout=180)
            print(json.dumps({k:e[k] for k in ("risk","checkedTables","checkedRows","fkProbes")} |
                             {"from":start,"to":end,"pending":len(e["pending"]),"productionAuthorized":False}))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("fixture","base-json","hero-json","scratch-root"): p.add_argument("--"+name,required=True,type=Path)
    a=p.parse_args()
    run(a.fixture,a.base_json,a.hero_json,a.scratch_root)
