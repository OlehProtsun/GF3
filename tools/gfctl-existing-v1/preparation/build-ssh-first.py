#!/usr/bin/env python3
"""Offline release packager. Reuse qualified Git/CI/OpenSSH verification; never sign, upload, run a host probe or install."""
import argparse
import ast
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import zipfile

HERE=Path(__file__).resolve().parent
OLD_ZIP="ccd6a985d2e62a12652817a2bc0db28892d6f068b809865a7e1e29556853c9d0"
LEGACY="d16b4b0958f720ae63058a9a6448394c3f60d66efa60a49a49aaaf3b06ed60d6"
OPENSSH="d52b2229c83d6461c1d42cc134c61af0d9869b0a7cc38a12e2fa12e712eb0e92"
OLD_TOOL="5ed42ce5470a6511246ae8357f3db61af812aef8"
BASE="1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
TARGET="566390e0ac3be1c75311c712b7a52234b904e24f"
TARGET_TREE="7ac0982e4c1369a6f57ecd8e51f4e83401fc3d09"
CHANGES="ac791d1c146ad4bb817e259315455936c0a70d066f0ff460cabeb959fe75f7ce"
MIG="a9e55199cd6af8a3f0c021a7aa9deb6865433b1c"

def need(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def named(src,names):
    t=ast.parse(src);out={}
    for n in t.body:
        if isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in names:
            need(n.name not in out,"ambiguous reviewed helper");out[n.name]=ast.get_source_segment(src,n)
        elif isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in names:
            key=n.targets[0].id;need(key not in out,"ambiguous reviewed constant");out[key]=ast.get_source_segment(src,n)
    need(set(out)==set(names),"missing reviewed primitive")
    return "\n\n".join(out[n] for n in names)+"\n"

def bounded_zip(files):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for name,value in sorted(files.items()):
            zi=zipfile.ZipInfo(name,date_time=(2020,1,1,0,0,0));zi.create_system=3
            zi.external_attr=(0o100644<<16);zi.compress_type=zipfile.ZIP_DEFLATED;z.writestr(zi,value)
    raw=stream.getvalue();need(len(raw)<=4<<20,"inner exceeds qualified owner verification bound")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        need(len(z.namelist())==25 and z.testzip() is None,"new inner roster or CRC differs")
    return raw

def repin_var(source,name,val):
    src,n=re.subn(r"(?m)^"+name+r'="[^"\r\n]+"$',name+"="+json.dumps(val),source)
    need(n==1,"missing fixed source pin: "+name)
    return src

def complete_inner(frozen,kit,index,pins,git):
    # Reuse the official reviewed 25-member layout; no archived executable from
    # a different generation is packaged as current. verify-kit trusts this kit.
    with zipfile.ZipFile(io.BytesIO(frozen)) as z:
        old=z.read("PREVIEW-INSTALL-5ed42ce.zip");draft=z.read("PREPARATION/draft-install.py").decode()
        restore=z.read("PREPARATION/verify-local-v1-restore.py").decode();owner=z.read("PREPARATION/owner-sign.py").decode()
    need(sha(old)=="4d65947a093265b294cfe5ad5658402ae7ab491320a901ecaf0f3942e8fc6477" and sha(owner.encode())==OPENSSH,
         "unexpected historical owner signer/inner")
    with zipfile.ZipFile(io.BytesIO(old)) as z:
        roster=set(z.namelist());verifier=z.read("verify-kit.py").decode()
    fixed={r["name"]:r for r in index["members"].values()}
    need(len(fixed)==15 and set(p.name for p in kit.iterdir())==set(fixed)|{"kit.json"},"unsigned stock kit inventory differs")
    members={}
    for n in fixed:
        row=fixed[n];p=kit/n;need(n==p.name and not p.is_symlink() and p.is_file(),"unexpected kit member")
        raw=p.read_bytes();need(len(raw)==row["bytes"] and sha(raw)==row["sha256"],"wrong actual kit payload")
        members["kit/"+n]=raw
    members["kit/kit.json"]=(kit/"kit.json").read_bytes()
    refs=[p for p in roster if p.startswith("reference/")]
    need(len(refs)==4,"unexpected reference layout")
    for p in refs:members[p]=git("cat-file","blob",pins["tool_source"]+":"+p[len("reference/"):])
    old_pin="46cb893326789889f29e0ead6ed65daec06aea956978733957752a366289df47"
    need(verifier.count(old_pin)==1,"unknown kit verifier");members["verify-kit.py"]=verifier.replace(old_pin,pins["kit_sha256"]).encode()
    members["INSTALLATION.uk.md"]=("PREVIEW / HOLD. Сам по собі цей комплект не дозволяє встановлення. APP "+pins["target"]+
        "; TOOL "+pins["tool_source"]+". Дії: SSH-DEPLOY.uk.md та звірка контрольних сум.\n").encode()
    members["STOCK-REFERENCE.uk.md"]=("Чотири штатні reference взято з повного TOOL "+pins["tool_source"]+
        ". Архів перепаковано з актуальних байтів; доказів production не повторює.\n").encode()
    canon=lambda x:(json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()
    members["REVIEW-BASIS.json"]=canon({**pins,"kind":"GFCTL_SINGLE_HOST_SSH_REVIEW/1","production_install_authorized":False,
        "privilege_change_authorized":False,"historical_qualification_only_for_unchanged_bytes":True})
    members["MANIFEST.json"]=canon({n:sha(b) for n,b in members.items()})
    need(set(members)==roster,"official owner verifier shape differs")
    inner=bounded_zip(members);inner_name="PREVIEW-INSTALL-"+pins["tool_source"][:7]+".zip"
    values={"SHA":pins["tool_source"],"TREE":pins["tool_tree"],"INSTALL":sha(inner),"KIT":pins["kit_sha256"],
            "PYZ":pins["passive_sha256"],"HOOKS":pins["hooks_sha256"],"ENTRY":index["members"]["operator-entry"]["sha256"]}
    for name,val in values.items():owner=repin_var(owner,name,val)
    owner=owner.replace("frozen c0032b9 release","exact release "+pins["tool_source"][:7])
    need("c0032b9" not in owner and OLD_TOOL not in owner and "5ed42ce" not in draft[160:],"obsolete owner tool label")
    draft=draft.replace(OLD_TOOL[:7],pins["tool_source"][:7])
    pyz=members["kit/gfctl-live-r4.pyz"]
    with zipfile.ZipFile(io.BytesIO(pyz)) as z:wheel=z.read("wheels/gfctl-2.0.0-py3-none-any.whl")
    for name,val in (("INSTALL",inner),("PAYLOAD",pyz),("WHEEL",wheel)):
        restore,n=re.subn(r"(?m)^"+name+r"=\([^\n]+\)$",name+"="+repr((len(val),sha(val))),restore)
        need(n==1,"restore inner pin was not unique")
    restore=restore.replace("verify-local-v1-restore.py INSTALL.zip","verify-local-v1-restore.py "+inner_name)
    return {inner_name:inner,"owner-sign.py":owner.encode(),"draft-install.py":draft.encode(),
            "verify-local-v1-restore.py":restore.encode()}

def bound_candidate(repo,target,tool,helpers):
    # A branch name, floating HEAD or GitHub run success cannot replace exact source identity.
    need(type(target) is str and re.fullmatch(r"[a-f0-9]{40}",target),"one exact APP SHA required")
    base_tree,mig,old=helpers["delta"](repo,BASE,TARGET)
    need(base_tree==TARGET_TREE and mig==MIG and sha(helpers["canon"](old))==CHANGES,"reference 13-path bridge changed")
    tree,mig,actual=helpers["delta"](repo,BASE,target)
    by_old={row["path"]:row for row in old}
    hook="deploy/security/gf3_same_host_control.py"
    actual_hook=helpers["git"](repo,"rev-parse","--verify",tool+":"+hook).decode("ascii").strip()
    for row in actual:
        original=by_old[row["path"]]
        expected={**original,"new_blob":actual_hook} if row["path"]==hook else original
        need(row==expected,"new first APP must differ from qualified template only by the exact installed control hook")
    need(mig==MIG and set(by_old)=={r["path"] for r in actual},"incomplete previous bridge")
    return tree,sha(helpers["canon"](actual))

def build(old,repo,kit,tool,out,*,target=TARGET):
    need(re.fullmatch(r"[a-f0-9]{40}",tool) and not out.exists() and not out.is_symlink(),"exact TOOL, new output directory required")
    frozen=old.read_bytes();need(len(frozen)==14672768 and sha(frozen)==OLD_ZIP,"incorrect historical reference INSTALL")
    with zipfile.ZipFile(io.BytesIO(frozen)) as z:
        legacy=z.read("PREPARATION/first-transition/first-transition-owner.py")
        shared=z.read("PREPARATION/first-transition/owner-sign-shared.py")
        pre=z.read("PREPARATION/gf3-prod-preflight-5ed42ce.py")
    need(sha(legacy)==LEGACY and sha(shared)==OPENSSH,"unreviewed legacy source")
    pre=pre.decode();need(pre.count(OLD_TOOL)==1 and pre.count(OLD_TOOL[:7])==2,"preflight pin changed")
    pre=pre.replace(OLD_TOOL,tool).replace("exact candidate "+OLD_TOOL[:7],"exact candidate "+tool[:7])
    legacy=legacy.decode();shared=shared.decode()
    code='''#!/usr/bin/env python3
"""One native approval for the sealed first GF3 release. Only the operator's LOCAL OpenSSH may sign.
check = no signature; sign = one explicit decision. No SSH, deploy, publication or host mutation.
"""
import argparse, base64, hashlib, json, os, re, socket, stat, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request

'''
    code+=named(legacy,("BASE","MIG","REPO","BRANCH","WF","WFP","URL","WHO","NS","KIND","HOOK","ROWS","ZERO",
                "need","sha","hx","pos","canon","pairs","obj","data","git","delta","inspect","NoRedirect","gh","ci",
                "check_sig","checked_readiness_inputs","enrollment","owner_tty","grant"))
    need(code.count("u=URL+path+")==1,"GitHub read-only transport anchor changed")
    code=code.replace("u=URL+path+","u=(URL+path if path else URL.rstrip('/'))+")
    code+=named(shared,("content","public_bytes","kg","local_owner_key","sshsig"))
    helpers={};exec(compile(code,"<reviewed-owner-primitives>","exec"),helpers)
    index_raw=(kit/"kit.json").read_bytes();hooks_raw=(kit/"hooks-manifest.json").read_bytes()
    index=helpers["obj"](index_raw,True);hooks=helpers["obj"](hooks_raw,True)
    g=lambda *args:helpers["git"](repo,*args).decode("ascii").strip()
    need(g("rev-parse","--verify",tool+"^{commit}")==index["source"]==hooks["source_commit"]==tool
        and g("rev-parse","--verify",tool+"^{tree}")==index["tree"]==hooks["source_tree"],"wrong actual TOOL commit/tree")
    # Bind BOTH actual code and inventory of the new installer, never substitute the archived APP/TOOL kit.
    for role,src in (("setup","tools/gfctl-existing-v1/preflight.py"),("operator-installer","tools/gfctl-operator/install.py")):
        row=index["members"][role];p=(kit/row["name"]).read_bytes()
        need(p==helpers["git"](repo,"cat-file","blob",tool+":"+src) and sha(p)==row["sha256"]
            and len(p)==row["bytes"] and b"ssh-enable" in p,"new signed SSH entry not in the kit")
    actual_tree,actual_changes=bound_candidate(repo,target,tool,helpers)
    pins=dict(before=BASE,target=target,target_tree=actual_tree,migrations_tree=MIG,changes_sha256=actual_changes,
              tool_source=tool,tool_tree=index["tree"],kit_sha256=sha(index_raw),hooks_sha256=sha(hooks_raw),
              passive_sha256=index["members"]["passive-package"]["sha256"])
    helpers["inspect"](repo,kit,pins)  # real original 13-path ancestry, target blobs and installed hooks
    code+="\nPINS="+repr(pins)+"\n\n"+(HERE/"ssh-first-owner.inc.py").read_text(encoding="utf-8")
    compile(code,"first-ssh-owner.py","exec")
    # Same independently enrolled public keys and actual site/TOOL facts. Continuation,
    # code-only rollback and first migration-grant are different scopes/namespaces.
    cut="def source_ci():"
    need(code.count(cut)==1,"one-time signer primitive boundary changed")
    management=code[:code.index(cut)]+(HERE/"management-owner.inc.py").read_text(encoding="utf-8")
    compile(management,"management-owner.py","exec")
    files={"first-ssh-owner.py":code.encode(),"management-owner.py":management.encode(),"gf3-prod-preflight-"+tool[:7]+".py":pre.encode(),
           "SSH-FIRST-RELEASE.json":helpers["canon"](pins),"SSH-DEPLOY.uk.md":(HERE/"SSH-DEPLOY.uk.md").read_text(encoding="utf-8").replace("{{EXACT_FIRST_APP}}",pins["target"]).encode("utf-8")}
    files.update(complete_inner(frozen,kit,index,pins,lambda *args:helpers["git"](repo,*args)))
    out.mkdir(mode=0o700)
    for n,b in files.items():
        with (out/n).open("xb") as f:f.write(b)
    sums="".join(sha(b)+"  "+n+"\n" for n,b in sorted(files.items()))
    with (out/"SHA256SUMS.txt").open("xb") as f:f.write(sums.encode())
    return dict(tool=tool,kit_sha256=sha(index_raw),files=len(files),owner_script_sha256=sha(files["first-ssh-owner.py"]),
                install_authorized=False,first_grant_created=False)

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("historical-install","repo","kit","out"):p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--expect-tool",required=True)
    p.add_argument("--expect-app",required=True,help="Exact reviewed 13-path APP or separately re-sealed, identical-tree canonical merge SHA")
    a=p.parse_args()
    print(json.dumps(build(a.historical_install,a.repo,a.kit,a.expect_tool,a.out,target=a.expect_app),sort_keys=True))
if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,TypeError,zipfile.BadZipFile) as e:
        print("SSH-FIRST build refused:",str(e),file=sys.stderr);sys.exit(3)
