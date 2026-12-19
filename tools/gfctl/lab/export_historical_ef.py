"""Reproduce the two immutable historical EF catalogs from local Git objects.

Laboratory-only: compiles application code. Use an isolated disposable environment
with a local .NET SDK, warm NuGet cache, no credentials or production mounts.
Never run an arbitrary branch in a host-side release validator.
"""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

BASE = "465a2d840563583e237436472259354bd13bdf13"
HERO = "610ba19eab2b342cd24775ee5290d70e1a39be00"
ROOT = Path(__file__).resolve().parents[3]
CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net10.0</TargetFramework><OutputType>Exe</OutputType>
  <Nullable>enable</Nullable><ImplicitUsings>enable</ImplicitUsings>
  <EnableDefaultCompileItems>false</EnableDefaultCompileItems></PropertyGroup>
  <ItemGroup><Compile Include="Program.cs"/><Compile Include="GfctlEfCatalog.cs"/>
  <ProjectReference Include="DataAccessLayer/DataAccessLayer.csproj"/></ItemGroup>
</Project>"""


def export(sha, out, *, temp_root=None):
    if sha not in (BASE, HERO):
        raise ValueError("This historical harness only accepts the reviewed local Git objects.")
    blob = subprocess.check_output(["git", "archive", "--format=zip", sha, "DataAccessLayer"], cwd=ROOT)
    with tempfile.TemporaryDirectory(prefix="gfctl-pinned-ef-", dir=temp_root) as tmp:
        work = Path(tmp).resolve(strict=True)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            for info in archive.infolist():
                parts = Path(info.filename).parts
                if not parts or parts[0] != "DataAccessLayer" or ".." in parts:
                    raise ValueError("Unexpected Git tree path")
                archive.extract(info, work)
        # Reuse the same reader for independently built OLD source. Its options helper
        # was introduced by v2; historical registration uses exactly this UseSqlite call.
        source = (ROOT / "GF3.WebApi/Infrastructure/GfctlEfCatalog.cs").read_text("utf8")
        old_config = (work / "DataAccessLayer/Models/DataBaseContext/Extensions.cs").read_text("utf-8-sig")
        if "options.UseSqlite(workspace.ConnectionString)" not in old_config:
            raise ValueError("Legacy registration changed; review the inspector adapter")
        source = source.replace('DataAccessLayer.Models.DataBaseContext.Extensions.ConfigureSqlite(options, "Data Source=:memory:");',
                                'options.UseSqlite("Data Source=:memory:");')
        (work / "GfctlEfCatalog.cs").write_text(source, encoding="utf8")
        (work / "Program.cs").write_text("WebApi.Infrastructure.GfctlEfCatalog.WriteIsolatedCatalog();", encoding="utf8")
        (work / "Historical.csproj").write_text(CSPROJ, encoding="utf8")
        cache = Path(os.environ.get("NUGET_PACKAGES", Path.home()/".nuget"/"packages")).resolve(strict=True)
        cmd = ["dotnet", "restore", "Historical.csproj", "--source", str(cache), "-p:NuGetAudit=false", "-v:q"]
        subprocess.run(cmd, check=True, cwd=work, timeout=180)
        subprocess.run(["dotnet", "build", "Historical.csproj", "--no-restore", "-c", "Release", "-v:q"],
                       check=True, cwd=work, timeout=240)
        binary = work / "bin/Release/net10.0/Historical.dll"
        # Create report only once; never overwrite a canonical enrollment record.
        with Path(out).open("xb") as stream:
            subprocess.run(["dotnet", str(binary)], check=True, cwd=work, stdout=stream, timeout=180)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--revision", required=True, choices=[BASE, HERO])
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--temp-root", type=Path)
    a = p.parse_args()
    export(a.revision, a.output, temp_root=a.temp_root)
