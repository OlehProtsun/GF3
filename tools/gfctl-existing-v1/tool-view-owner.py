#!/usr/bin/env python3
"""Offline role-separated draft/signing of ONE exact managed title update. Never SSH, upload, approve a release or install."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess as sp
import sys
import tempfile
import time

SCOPE="same-host-operator-presentation-only/1"
OP_NS="gfctl-live-placement-operation-v1"
SITE_NS="gf3-same-host-operator-entry-v2"
SITE_BASE_NS="gf3-same-host-managed-hooks-site-v1"
LABEL=r"GF3 Control(?: · [A-Za-zА-Яа-яІіЇїЄєҐґ0-9 -]{3,32})?"
TUI="lib/gfctl/tui/single_host_deploy.py"

def need(ok):
    if not ok:raise ValueError("unapproved, stale or incompatible tool subject")

def canon(o):return (json.dumps(o,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")
def sha(b):return hashlib.sha256(b).hexdigest()
def hx(v,n):return type(v) is str and re.fullmatch(r"[a-f0-9]{%s}"%n,v) is not None
def pairs(rows):
    out={}
    for k,v in rows:need(k not in out);out[k]=v
    return out
def decode(raw):return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:need(False))
def contents(path,bound):
    p=Path(path);s=p.lstat();need(stat.S_ISREG(s.st_mode) and not p.is_symlink() and 0<s.st_size<=bound)
    with p.open("rb") as f:b=f.read(bound+1)
    need(0<len(b)<=bound);return b
def offer_line(raw):
    rows=[decode(s) for s in raw.splitlines() if s.strip()]
    offer=[r for r in rows if r.get("result")=="SIGN_NEW_MANAGED_TITLE_PROPOSALS"]
    need(len(offer)==1);return offer[0]
def local_key(authority,role):
    who,base=("gfctl-live-operation",OP_NS) if role=="operation" else ("gf3-hook-site",SITE_BASE_NS)
    head=(who+' namespaces="'+base+'" ssh-ed25519 ').encode("ascii")
    need(authority.startswith(head) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",authority[len(head):]))
    key=base64.b64decode(authority[len(head):-1],validate=True)
    need(len(key)==51 and key.startswith(b"\0\0\0\x0bssh-ed25519\0\0\0 "))
    ns=OP_NS if role=="operation" else SITE_NS
    approved=(who+' namespaces="'+ns+'" ssh-ed25519 ').encode("ascii")+authority[len(head):]
    return who,ns,sha(key),approved
def material(preview,offer,host,old_manifest,new_manifest,role,allowed,now):
    need(role in ("operation","site"))
    v=preview["preview"];p=offer["plan"];h=sha(canon(p))
    need(set(preview)=={"result","preview","preparation_sha256","writes"} and preview["writes"] is False
         and preview["result"]=="PREVIEW_ONLY_NO_SIGNING_YET" and sha(canon(v))==preview["preparation_sha256"]
         and v["kind"]=="gfctl-managed-title-drain-preview/1" and offer["result"]=="SIGN_NEW_MANAGED_TITLE_PROPOSALS"
         and offer["writes"] is False and h==offer["plan_sha256"] and p["kind"]=="gfctl-managed-presentation-plan/1"
         and v["scope"]==p["scope"]==SCOPE and v["host_id"]==p["host_id"]==host and re.fullmatch(r"[a-z][a-z0-9-]{0,62}",host)
         and all(p[k]==v["host"][k] and hx(p[k],64) for k in ("machine_sha256","firmware_sha256","boot_sha256"))
         and v["request"]==p["request_id"] and hx(v["request"],32) and v["request"]!="0"*32
         and v["before"]==p["before"] and re.fullmatch(r"gen-[a-f0-9]{64}",v["before"])
         and p["managed"]==v["managed"] and p["managed"]["owner"]=="v2" and p["action"]==v["action"] in ("upgrade","tool-rollback")
         and all(p[k] is False for k in ("unchanged","writer_authorized","activation_authorized","service_start")))
    pair=p["package_pair"];need(pair==v["package_pair"] and set(pair)=={"from","to","managed_title","files"})
    files=pair["files"];need(len(files)==1 and files[0]["path"]==TUI and files[0]["mode"]=="0444" and files[0]["type"]=="regular"
        and hx(files[0]["before"],64) and hx(files[0]["after"],64) and files[0]["before"]!=files[0]["after"])
    titles=pair["managed_title"];need(set(titles)=={"from","to"} and all(re.fullmatch(LABEL,n) for n in titles.values()) and titles["from"]!=titles["to"])
    for kind,body in (("from",old_manifest),("to",new_manifest)):
        m=decode(body);item=pair[kind];need(m["kind"]=="gfctl-existing-v1-kit/4" and m["installation_authorized"] is False
            and m["activation_authorized"] is False and item["kit_sha256"]==sha(body) and item["source"]==m["source"]
            and hx(m["source"],40) and item["tree"]==m["tree"] and hx(m["tree"],40) and item["version"]=="2.0.0+g"+item["source"]
            and item["bundle_sha256"]==m["members"]["passive-package"]["sha256"] and hx(item["bundle_sha256"],64)
            and all(hx(item[k],64) for k in ("core_wheel_sha256","config_schema_sha256")))
    start,end=([pair["from"],pair["to"]] if p["action"]=="upgrade" else [pair["to"],pair["from"]])
    need(start["source"]!=end["source"] and start["bundle_sha256"]==p["installed_before"] and v["target"]==end
         and start["config_schema_sha256"]==end["config_schema_sha256"] and p["source_sha"]==end["source"]
         and end["bundle_sha256"]==p["target"]==p["bundle_sha256"] and p["slot_metadata_sha256"]==v["slot_metadata_sha256"]
         and hx(p["slot_metadata_sha256"],64))
    fence=p["native_fence"];a=offer["operation_proposal"];managed=p["managed"];now=int(now)
    need(fence["kind"]=="gfctl-native-plans-drained/1" and hx(fence["nonce"],32)
         and fence["stock_plan_ttl_seconds"]==v["stock_plan_ttl_seconds"]==300 and type(fence["issued_after"]) is type(fence["wall_start"]) is int
         and fence["issued_after"]-fence["wall_start"]>=301 and type(a["issued"]) is int and type(p["expires"]) is int
         and fence["issued_after"]<=a["issued"]<=now<p["expires"]<=a["issued"]+120)
    out={"kind":"gfctl-managed-presentation-approval/1","issued":a["issued"],"plan_sha256":h,
         **{k:p[k] for k in ("scope","action","request_id","machine_sha256","boot_sha256","before","target","host_id","bundle_sha256","expires",
                             "writer_authorized","activation_authorized")}}
    need(a==out)
    cap={"kind":"gf3-same-host-operator-entry/2","scope":"fixed-local-operator-tty","operator_command":"/usr/local/bin/gfctl-v2",
         "grants_writer":False,"generation_sha256":h,"source_sha":end["source"],"slot_sha256":end["bundle_sha256"],
         "slot_metadata_sha256":p["slot_metadata_sha256"],"machine_sha256":managed["operator_machine_sha256"],
         "entry_sha256":managed["entry_sha256"],"stock_review_sha256":managed["stock_review_sha256"]}
    need(all(hx(cap[n],64) for n in ("machine_sha256","stock_review_sha256","entry_sha256")) and offer["operator_proposal"]==cap)
    who,ns,pin,trust=local_key(allowed,role)
    keys=managed["role_pins"];need(set(keys)=={"publisher","site","approval","live_release","live_site","live_observation","live_operation"}
        and len(set(keys.values()))==7 and all(hx(n,64) for n in keys.values()) and pin==keys["live_operation" if role=="operation" else "site"])
    return ("approval.json" if role=="operation" else "admission.json",canon(out if role=="operation" else cap),who,ns,trust)
def keygen():
    app=Path(os.environ["SystemRoot"])/"System32/OpenSSH/ssh-keygen.exe" if os.name=="nt" else Path("/usr/bin/ssh-keygen")
    need(app.is_absolute() and app.is_file());return str(app)
def sign_verified(filename,raw,who,ns,trust,key,binary=None):
    binary=binary or keygen()
    # Do not open the private identity, use the SSH agent, log key material, create a key, or transfer any file.
    env={k:v for k,v in os.environ.items() if not k.startswith("SSH_")}
    signed=sp.run([binary,"-Y","sign","-n",ns,"-f",str(key),"-"],input=raw,stdout=sp.PIPE,env=env,check=True,timeout=60).stdout
    need(signed.startswith(b"-----BEGIN SSH SIGNATURE-----") and len(signed)<=2048)
    with tempfile.TemporaryDirectory() as temp:
        t=Path(temp);(t/"allowed").write_bytes(trust);(t/"sig").write_bytes(signed)
        sp.run([binary,"-Y","verify","-I",who,"-n",ns,"-f",str(t/"allowed"),"-s",str(t/"sig")],
               input=raw,stdout=sp.DEVNULL,stderr=sp.DEVNULL,check=True,env=env,timeout=10)
    return {filename:raw,filename+".sig":signed}
def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);parser.add_argument("role",choices=("site","operation"))
    for v in ("host","preview","offer","old-kit","new-kit","allowed-signers"):parser.add_argument("--"+v,required=True)
    parser.add_argument("--key-file");parser.add_argument("--out");parser.add_argument("--sign",action="store_true");a=parser.parse_args()
    args=(decode(contents(a.preview,16384)),offer_line(contents(a.offer,49152)),a.host,contents(a.old_kit,8192),contents(a.new_kit,8192),
          a.role,contents(a.allowed_signers,1024))
    row=material(*args,time.time());p=args[1]["plan"]
    print("HOST:",a.host,"ROLE:",a.role,"ACTION:",p["action"],"REQUEST:",p["request_id"])
    print("From:",p["installed_before"],"To:",p["target"],"SOURCE:",p["source_sha"],"EXPIRY:",p["expires"],"PLAN:",sha(canon(p)))
    print("Titles:",p["package_pair"]["managed_title"],"; no APP, DB, owner, or service change.")
    if not a.sign:print("PREVIEW ONLY. No signature generated.");return
    need(sys.stdin.isatty() and sys.stdout.isatty() and a.key_file and a.out and not os.path.lexists(a.out)
         and not (hasattr(os,"geteuid") and os.geteuid()==0) and not any(os.environ.get(k) for k in ("SSH_CONNECTION","SSH_CLIENT","SSH_TTY"))
         and socket.gethostname().split(".")[0].lower()!="gf-prod-01")
    k=Path(a.key_file);need(k.is_file() and not k.is_symlink() and not str(k.resolve()).startswith(("//","\\\\")))
    need(input("Verify release review and exact independent authority. Type SIGN "+a.role+": ")=="SIGN "+a.role)
    row=material(*args,time.time());result=sign_verified(*row,k.resolve())
    material(*args,time.time())
    dest=Path(a.out);dest.mkdir(exist_ok=False,mode=0o700)
    for n,b in result.items():
        with (dest/n).open("xb") as f:f.write(b)
    print("Two local role files verified. No transfer or server action.")
if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,EOFError,sp.SubprocessError):print("STOP: signature operation not admitted",file=sys.stderr);sys.exit(2)
