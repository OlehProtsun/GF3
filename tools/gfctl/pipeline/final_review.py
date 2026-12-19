"""Build the local final-integration review. No remotes, publication, deploy or old ZIP overwrite."""
from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

# Also work with python -I explicitly selecting this file.
HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import review_integrity as v
from package_review import gallery_entries

FINAL_NAME = "GFCTL-v2-Final-Integration-Review.zip"
OLD_NAME = "GFCTL-v2-Implementation-Review.zip"


def check_clean(root,final):
    v.need(v.git(root,["rev-parse","HEAD"]).decode().strip() == final and
           v.git(root,["branch","--show-current"]).strip()==b"gfctl-v2", "select exact local gfctl-v2 final HEAD")
    v.need(not v.git(root,["status","--porcelain=v1","-z","--untracked-files=all"]), "dirty index or working tree")


def changes(root,a,b):
    raws = v.git(root,["diff","--raw","--no-abbrev","--no-renames","--no-ext-diff","--no-textconv","-z",a,b,"--"]).split(b"\0")
    out = []
    v.need(raws[-1]==b"" and len(raws)%2==1,"unexpected Git raw diff")
    for pos in range(0,len(raws)-1,2):
        m1,m2,id1,id2,status_code=raws[pos].decode().removeprefix(":").split()
        n=raws[pos+1].decode()
        v.need(v.allowed_source(n) and status_code in {"A","M","D"} and
               m1 in v.MODES|{"000000"} and m2 in v.MODES|{"000000"}, f"unreviewed or non-regular changed path: {n}")
        out.append({"path":n, "before":[m1,id1] if m1!="000000" else None,
                    "after":[m2,id2] if m2!="000000" else None})
    return out


def patch_bytes(root,a,b):
    v.git(root,["diff","--check","--no-ext-diff","--no-textconv",a,b,"--"])
    patch=v.git(root,["diff","--no-ext-diff","--no-textconv","--no-renames","--full-index",
                      "--src-prefix=a/","--dst-prefix=b/","--no-color",a,b,"--"])
    v.content_ok("changes.patch",patch)
    return patch


def git_blobs(root,revision,needed):
    cmd=["ls-tree","-rzl",revision,"--","tools/gfctl","deploy/bootstrap","docs/operations/gfctl-v2",
         *sorted(v.EXACT|v.EXTERNAL_DEPS)]
    fil = {}
    total=0
    for part in v.git(root,cmd).split(b"\0"):
        if not part:
            continue
        meta,n=part.decode().split("\t",1)
        if n not in needed and not v.allowed_replay(n):
            continue
        mode,kind,identity,size=meta.split()
        v.need(mode in v.MODES and kind=="blob" and v.SHA.fullmatch(identity) and int(size)<=1_200_000,
               f"non-regular/oversized tracked source: {n}")
        fil[n]=(identity,int(size))
        total+=int(size)
    v.need(needed|v.EXTERNAL_DEPS <= set(fil) and total<=v.TOTAL_LIMIT//2,"missing/oversized source set")
    # Read only exact Git object identities obtained by local ls-tree; no working-tree filters or symlinks.
    batch=v.git(root,["cat-file","--batch"],"".join(k+"\n" for k,size in fil.values()).encode())
    data={}
    offset=0
    for n,(ident,size) in fil.items():
        end=batch.index(b"\n",offset)
        v.need(batch[offset:end].split()==[ident.encode(),b"blob",str(size).encode()],"unexpected Git object")
        b=batch[end+1:end+1+size]
        v.need(len(b)==size and v.blob_id(b)==ident and batch[end+1+size:end+2+size]==b"\n","changed blob")
        v.content_ok(n,b)
        data[n]=b
        offset=end+2+size
    v.need(offset==len(batch),"trailing object data")
    return data


def package_files(root,tested,final,initial,gallery):
    check_clean(root,final)
    for rev in (v.BASE,v.PREVIOUS,initial,tested,final):
        v.need(v.SHA.fullmatch(rev) and v.git(root,["cat-file","-t",rev]).strip()==b"commit", "full local commit SHA required")
    for a,b in ((v.BASE,v.PREVIOUS),(v.PREVIOUS,initial),(initial,tested),(tested,final)):
        v.git(root,["merge-base","--is-ancestor",a,b])
    before={"full":v.BASE,"previous":v.PREVIOUS,"tested":tested}
    index={k:changes(root,a,final) for k,a in before.items()}
    v.need(all(r["path"].startswith(v.DOC) for r in index["tested"]), "executable change after tested SHA")
    needed={r["path"] for group in index.values() for r in group if r["after"]}
    all_blobs=git_blobs(root,final,needed)
    full={r["path"] for r in index["full"] if r["after"]}
    files={"source/"+n:all_blobs[n] for n in full}
    files.update({"custody/final-only/"+n:all_blobs[n] for n in needed-full})
    deps={n:{"revision":final,"git_blob":v.blob_id(b),"kind":"changed" if n in full else "unchanged-dependency"}
          for n,b in all_blobs.items() if v.allowed_replay(n)}
    files.update({"replay/"+n:all_blobs[n] for n in deps})
    files["custody/replay-inventory.json"]=v.json_bytes(deps)
    files["custody/revisions.json"]=v.json_bytes({
        "base":v.BASE,"previous":v.PREVIOUS,"initial":initial,"tested":tested,"final":final,
        "tested_tree":v.git(root,["rev-parse",tested+"^{tree}"]).decode().strip(),
        "final_tree":v.git(root,["rev-parse",final+"^{tree}"]).decode().strip(),
        "branch":"gfctl-v2","clean":True,"previous_zip_sha256":v.OLD_ZIP_SHA,"changes":index})
    for name,k in v.PATCHES.items():
        files[name]=patch_bytes(root,before[k],final)
    files["custody/git-log.txt"]=v.git(root,["log","--no-decorate","--no-notes","--format=%h %s",
                                              "-n","100",v.BASE+".."+final])
    files["VERIFY.py"]=all_blobs["tools/gfctl/pipeline/review_integrity.py"]
    doc=all_blobs[v.FINAL_DOC+"README.uk.md"].decode("utf-8-sig")
    # The tracked Ukrainian guide remains byte-exact under source/. Rebase its relative Markdown links in this copy.
    import posixpath
    from urllib.parse import urlsplit
    def rebase(match):
        full, target=match.group(),match.group(1)
        uri=urlsplit(target)
        if uri.scheme or not uri.path or uri.netloc:
            return full
        new=posixpath.normpath(posixpath.join("source/"+v.FINAL_DOC,uri.path))
        return full.replace(target,new+("#"+uri.fragment if uri.fragment else ""),1)
    doc=v.MD_LINK.sub(rebase,doc)
    files["README.md"]=(doc.rstrip()+"\n\n## Перевірка автономного пакета\n\n"
        "Відкрийте [офлайн-галерею](gallery/index.html). Кадри DEMO не доводять виконання операцій на VM. "
        "Реальні вимірювання, пропуски та блокери наведено окремо в [матриці](source/"+v.FINAL_DOC+"matrix.json).\n\n"
        "З каталогу, куди розпаковано ZIP, виконайте команди нижче. У Windows замініть python3 на py -3.11. "
        "Для перевірки патчів потрібен локальний Git, для тестів — Python 3.11 зі стандартним venv/ensurepip. "
        "DEMO також потребує Textual із зафіксованих офлайн-коліс. Не встановлюйте й не запускайте службу на production.\n\n"
        "\x60\x60\x60text\npython3 -I -B VERIFY.py /path/to/this-review.zip\n"
        "python3 -I -B replay/tools/gfctl/pipeline/replay_python.py test --verbose\n"
        "python3 -I -B replay/tools/gfctl/pipeline/replay_python.py demo\n\x60\x60\x60\n\n"
        "Linux/VM, Docker, .NET, frontend, Guard, інтеграційні та SSH-сценарії не є результатом Python-replay. "
        "Для них потрібні повний checkout відповідної Git-ревізії та окремі дозволені ресурси. "
        "Перевірте зовнішній SHA-256, отриманий окремо: вбудований маніфест сам по собі не встановлює довіру до ZIP.\n"
        ).encode()
    files.update(gallery_entries(gallery,tested))
    files["gallery/demo.html"]=files.pop("gallery/index.html")
    lab_results=v.obj(all_blobs[v.FINAL_DOC+"matrix.json"])["demos"]
    rows="\n".join(f"<tr><td>{html.escape(k)}</td><td>{html.escape(row['status'])}</td><td>{html.escape(row['detail'])}</td></tr>"
                   for k,row in sorted(lab_results.items()))
    records=v.obj(files["gallery/index.json"])
    if isinstance(records,dict):
        records=records.get("renders") or records["entries"]
    menu="\n".join(f'<li>DEMO · {html.escape(x["file"])} · <a href="{html.escape(x["file"])}">SVG</a> · '
        f'<a href="{html.escape(x["file"][:-4]+".txt")}">text</a> · SHA-256 <code>{html.escape(x["sha256"])}</code></li>' for x in records)
    files["gallery/index.html"]=(f'<!doctype html><meta charset="utf-8"><title>GFCTL · evidence</title><h1>GFCTL v2 · локальний огляд</h1>'
         f'<p>Перевірена ревізія: <code>{tested}</code></p><h2>DEMO · синтетичний інтерфейс</h2>'
         '<p><a href="demo.html">Відкрити візуальну галерею</a>. Ці екрани не є лабораторними доказами.</p>'
         '<h2>Окремі лабораторні сценарії · не DEMO</h2>'
         f'<table><tr><th>ID</th><th>Статус</th><th>Обсяг та межі</th></tr>{rows}</table>'
         f'<p><a href="../source/{v.FINAL_DOC}matrix.json">Операторські режими, посилання на докази та блокери</a>.</p>'
         f'<h2>Розмір, режим, текст і хеші кадрів</h2><ul>{menu}</ul>').encode()
    return files


def zip_to(path,files):
    v.need("MANIFEST.json" not in files,"manifest cannot be supplied")
    v.need(len(files)+1<=v.ENTRY_LIMIT and sum(map(len,files.values()))<=v.TOTAL_LIMIT,"bundle limits exceeded")
    for n,b in files.items():
        v.classify(n)
        v.content_ok(n,b)
    manifest=v.json_bytes({n:{"sha256":v.sha(b),"bytes":len(b)} for n,b in files.items()})
    with open(path,"xb") as wire:
        with zipfile.ZipFile(wire,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=7) as z:
            for n,b in sorted({**files,"MANIFEST.json":manifest}.items()):
                info=zipfile.ZipInfo(n,date_time=(1980,1,1,0,0,0))
                info.compress_type=zipfile.ZIP_DEFLATED
                info.create_system=3
                info.external_attr=(stat.S_IFREG|0o644)<<16
                z.writestr(info,b)
        wire.flush()
        os.fsync(wire.fileno())


def replay_from_zip(path,python,scratch):
    files=v.read_zip(path)
    stage=scratch/"unpacked"
    stage.mkdir()
    for n,b in files.items():
        if n.startswith("replay/"):
            f=stage/n
            f.parent.mkdir(parents=True,exist_ok=True)
            with f.open("xb") as w:
                w.write(b)
    dep_tree=v.sha(files["custody/replay-inventory.json"])
    root=stage/"replay"
    temp=scratch/"local-temp"
    temp.mkdir()
    env={k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC","LANG","LC_ALL") if k in os.environ}
    executables=[str(python.parent),str(Path(shutil.which("git")).resolve().parent)]
    if os.name=="nt":
        windir=Path(os.environ["SystemRoot"])
        executables += [str(windir/"System32"),str(windir)]
    else:
        executables += ["/usr/bin","/bin"]
    env.update(PATH=os.pathsep.join(executables), HOME=str(temp), USERPROFILE=str(temp), TMPDIR=str(temp),
               TEMP=str(temp), TMP=str(temp), GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM="1",
               GIT_CEILING_DIRECTORIES=str(stage), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PIP_NO_INDEX="1", PIP_CONFIG_FILE=os.devnull, NO_COLOR="1")
    try:
        p=subprocess.run([str(python),"-I","-B",str(root/v.REPLAY_SCRIPT),"test"], cwd=root,env=env,
                         capture_output=True,stdin=subprocess.DEVNULL,timeout=1200)
    except subprocess.TimeoutExpired:
        return {"schema":1,"status":"BLOCKED","detail":"isolated Python discovery timed out",
                "replay_inventory_sha256":dep_tree}
    try:
        result=v.obj(p.stdout.strip())
    except (ValueError,TypeError):
        return {"schema":1,"status":"FAIL","detail":"standalone runner returned no single valid summary; rerun --verbose",
                "returncode":p.returncode,"replay_inventory_sha256":dep_tree}
    v.need(isinstance(result,dict) and result.get("status") in {"PASS","PASS_WITH_SKIPS","FAIL"} and
           (p.returncode==0)==(result["status"]!="FAIL"),"invalid replay status")
    result["replay_inventory_sha256"]=dep_tree
    return result


def destination(parent,final):
    first=parent/FINAL_NAME
    if not os.path.lexists(first):
        return first
    other=parent/(first.stem+"-"+final[:12]+first.suffix)
    v.need(not os.path.lexists(other),"archive and revision-specific alternate already exist; refusing overwrite")
    return other


def build(root,output_dir,old,tested,final,initial,gallery,python):
    root=root.resolve(strict=True)
    for path in (output_dir,gallery,old):
        v.need(not path.is_symlink() and (path.lstat().st_file_attributes & 0x400 == 0 if os.name=="nt" else True),
               "linked input or output is not allowed")
    out=output_dir.resolve(strict=True)
    old=old.resolve(strict=True)
    python=python.resolve(strict=True)
    v.need(old.name==OLD_NAME and old.parent==out and not out.is_relative_to(root) and
           old.is_file() and old.stat().st_size< v.TOTAL_LIMIT and v.sha(old.read_bytes())==v.OLD_ZIP_SHA,
           "expected original ZIP next to output, with exact prior SHA-256")
    v.need(python.is_file() and not python.is_relative_to(root),"standalone replay interpreter must be outside source checkout")
    output=destination(out,final)
    files=package_files(root,tested,final,initial,gallery)
    with tempfile.TemporaryDirectory(prefix="gfctl-final-review-",dir=out) as name:
        work=Path(name)
        provisional=work/"pre-replay.zip"
        zip_to(provisional,files)
        result=replay_from_zip(provisional,python,work)
        files["custody/python-replay.json"]=v.json_bytes(result)
        files["README.md"]+=("\nАвтономний Python-replay з чистої копії ZIP: **"+result["status"]+
            "**. [Машинний результат, пропуски та помилки](custody/python-replay.json).\n").encode()
        final_zip=work/"final.zip"
        zip_to(final_zip,files)
        v.verify(final_zip)
        check_clean(root,final)
        v.need(v.sha(old.read_bytes())==v.OLD_ZIP_SHA,"previous ZIP changed")
        os.link(final_zip,output)  # Atomic, exclusive, same filesystem. Never replace another review.
        return {"archive":str(output),"sha256":v.sha(output.read_bytes()),"bytes":output.stat().st_size,
                "files":len(files)+1,"python_replay":result,"previous_zip_unchanged":True}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path.cwd())
    p.add_argument("--matrix-template",action="store_true",help="print conservative NOT_RUN matrix from actual local CLI; no files or operator commands")
    p.add_argument("--tested")
    p.add_argument("--final")
    p.add_argument("--initial",default=v.PREVIOUS)
    p.add_argument("--gallery",type=Path)
    p.add_argument("--previous-zip",type=Path)
    p.add_argument("--python",type=Path,default=Path(sys.executable),help="Python 3.11 outside checkout; Textual optional")
    a=p.parse_args()
    if a.matrix_template:
        if any((a.tested,a.final,a.previous_zip,a.gallery)):
            p.error("--matrix-template is independent of packaging")
        template=v.matrix_skeleton((a.root/"tools/gfctl/gfctl/cli/__init__.py").read_bytes())
        print(v.json_bytes(template).decode("utf-8"),end="")
        return
    if not all((a.tested,a.final,a.previous_zip,a.gallery)):
        p.error("--tested, --final, --gallery and --previous-zip are required for packaging")
    print(json.dumps(build(a.root,a.previous_zip.parent,a.previous_zip,a.tested,a.final,a.initial,a.gallery,a.python),
                     ensure_ascii=True,sort_keys=True))


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError,zipfile.BadZipFile) as e:
        raise SystemExit("Local final review refused: "+str(e))
