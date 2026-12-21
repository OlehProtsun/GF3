"""Exercise the actual MSBuild item replacement without compiling or executing SQL."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[3]
OLD="610ba19eab2b342cd24775ee5290d70e1a39be00"
TARGET="Gf3LegacyMigrationSources.targets"
PROJECT="""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>
  <Import Project="Gf3LegacyMigrationSources.targets"/>
  <Target Name="Capture" DependsOnTargets="Gf3MaterializeLegacyEfCompilerInputs">
    <WriteLinesToFile File="$(ProbeOut)" Lines="@(Compile->'%(FullPath)')" Overwrite="true"/>
  </Target>
</Project>"""

def main():
    target=(ROOT/"DataAccessLayer"/TARGET).read_bytes()
    entries=ET.fromstring(target).findall("ItemGroup/_Gf3EnrolledSqlSource")
    assert len(entries)==12
    raw={}
    for item in entries:
        name=item.get("Include");blob=subprocess.check_output(["git","show",OLD+":DataAccessLayer/Migrations/"+name],cwd=ROOT)
        assert b"\r" not in blob and hashlib.sha256(blob).hexdigest()==item.get("GitBytesSha256")
        raw[name]=blob
    for layout in ("raw-git","lf","crlf","changed","missing","mixed","standalone-cr"):
        with tempfile.TemporaryDirectory(prefix="gf3-enrolled-inputs-") as t:
            tmp=Path(t);mig=tmp/"Migrations";mig.mkdir();(tmp/TARGET).write_bytes(target);(tmp/"Probe.csproj").write_text(PROJECT,encoding="utf-8")
            chosen=next(iter(raw));original={}
            for name,b in raw.items():
                if layout=="missing" and name==chosen:continue
                if layout=="crlf":b=b.replace(b"\n",b"\r\n")
                if layout=="changed" and name==chosen:b+=b"// not enrolled\n"
                if layout=="mixed" and name==chosen:b=b.replace(b"\n",b"\r\n",1)
                if layout=="standalone-cr" and name==chosen:b=b.replace(b"\n",b"\r",1)
                original[name]=b;(mig/name).write_bytes(b)
            # Meaningful newlines in an unreviewed quoted SQL value and identifier must survive.
            # This is not a migration or a SQL execution, only a future compiler input.
            other=mig/"20991201000000_Unrelated.cs"
            new_source=b'// untouched\r\nclass Future { const string Sql = @"SELECT \'one\r\ntwo\', ""column\r\nname"";"; }\r\n'
            other.write_bytes(new_source)
            result=tmp/"items.txt"
            cmd=["dotnet","msbuild","Probe.csproj","-nologo","-nr:false","-m:1","-v:minimal","-t:Capture","-p:ProbeOut="+str(result)]
            p=subprocess.run(cmd,cwd=tmp,capture_output=True,text=True,timeout=90)
            if layout in ("changed","missing","mixed","standalone-cr"):
                assert p.returncode and not result.exists() and ({"changed":"Immutable historical Git source changed","missing":"Missing legacy compiler input","mixed":"Mixed line endings","standalone-cr":"Unexpected standalone CR"}[layout]) in (p.stdout+p.stderr),p.stdout
                print(layout,"correctly refused");continue
            if p.returncode:raise RuntimeError(p.stdout+p.stderr)
            items=[Path(p) for p in result.read_text(encoding="utf-8-sig").splitlines()]
            assert len(items)==13 and len(set(items))==13 and other in items and other.read_bytes()==new_source
            actual={f.name:f for f in items if f!=other};assert set(actual)==set(raw)
            for name,file in actual.items():
                assert file.parent!=mig and file.parent.name=="gf3-enrolled-migrations"
                if not file.is_file():
                    physical=sorted(str(x.relative_to(tmp)) for x in tmp.rglob(name) if x.parent!=mig)
                    raise RuntimeError(f"Declared compiler path {file.relative_to(tmp)} does not exist; physical outputs: {physical}")
                assert file.read_bytes()==raw[name].replace(b"\n",b"\r\n") and (mig/name).read_bytes()==original[name]
            print(layout,"12/12 compiled inputs byte-identical; all originals and future quoted contents untouched")
if __name__=="__main__":main()
