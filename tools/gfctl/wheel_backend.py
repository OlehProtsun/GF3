"""Offline reproducible PEP 517 wheel: pure Python with zero base dependencies."""
import base64
import csv
import hashlib
import io
import pathlib
import zipfile
import tomllib

ROOT = pathlib.Path(__file__).parent
CFG = tomllib.loads((ROOT/"pyproject.toml").read_text(encoding="utf-8"))["project"]
VERSION = CFG["version"]
DIST = "gfctl-" + VERSION + ".dist-info"


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    filename = "gfctl-" + VERSION + "-py3-none-any.whl"
    files = {p.relative_to(ROOT).as_posix():p.read_bytes() for p in (ROOT/"gfctl").rglob("*")
             if p.is_file() and p.suffix in {".py",".json",".tcss"} and "__pycache__" not in p.parts}
    meta = ("Metadata-Version: 2.2\nName: gfctl\nVersion: "+VERSION+
            "\nSummary: Isolated GF laboratory console\nRequires-Python: >=3.11\nProvides-Extra: tui\nRequires-Dist: "+
            CFG["optional-dependencies"]["tui"][0]+"; extra == 'tui'\n\n")
    files[DIST+"/METADATA"]=meta.encode()
    files[DIST+"/WHEEL"]=b"Wheel-Version: 1.0\nGenerator: gfctl-wheel\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    files[DIST+"/entry_points.txt"]=("[console_scripts]\n"+"".join(
        k+" = "+v+"\n" for k,v in sorted(CFG["scripts"].items()))).encode()
    records=io.StringIO(newline="")
    writer=csv.writer(records,lineterminator="\n")
    for p,b in sorted(files.items()):
        h=base64.urlsafe_b64encode(hashlib.sha256(b).digest()).decode().rstrip("=")
        writer.writerow((p,"sha256="+h,len(b)))
    writer.writerow((DIST+"/RECORD","",""))
    files[DIST+"/RECORD"]=records.getvalue().encode()
    with zipfile.ZipFile(pathlib.Path(wheel_directory)/filename,"w") as archive:
        for p,b in sorted(files.items()):
            info=zipfile.ZipInfo(p,(1980,1,1,0,0,0))
            info.create_system=3
            info.external_attr=0o100644 << 16
            archive.writestr(info,b)
    return filename
