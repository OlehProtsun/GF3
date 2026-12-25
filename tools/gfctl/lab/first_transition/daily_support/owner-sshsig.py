#!/usr/bin/env python3
"""Offline owner-side helper for the frozen 65ce1ad release. No network, server commands or trust provisioning."""
import argparse, base64, hashlib, io, json, os, re, socket, stat, subprocess, sys, tempfile, time, zipfile
from pathlib import Path

SHA="65ce1ad6c5b8ead42ca1fd8e53b3329f2e110d5f"
TREE="4910f16275fac0e1aad91c709c48b8a22237992a"
V1="1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
INSTALL="2fa3210aa58f849c0a41f7d0bf2cda1db15616629d5bab74b7fa99bf6f0bd27c"
KIT="952f791ded054995b1a8feb4250df130ed26a8fbda6f7deedb6206bc7501c816"
PYZ="bd8a4fd7263591dbe2da6be998c5e07dbee49e64ab7b6e435c025a2d18329a97"
HOOKS="5d1dd9669bfd683d2dab7621032aeec71211e0be54057d8ac4c7bc3c629b66c3"
ENTRY="214dfe9fe674058fcc3035c1e3861e3a207b9ce1cd2d467d26e861eff84a3e52"
L="gfctl-live-"; LP="gfctl-live-placement-"; S="gf3-hook-site"; M="gf3-same-host-managed-hooks-"
BUNDLE={
 "release":[("kit.json",L+"release","gfctl-existing-v1-kit-manifest-v1",KIT),
            ("gfctl-live-r4.pyz",L+"release",LP+"release-v1",PYZ)],
 "publisher":[("hooks-manifest.json","gf3-hook-publisher",M+"publisher-v1",HOOKS)]}
# Only finite installation ceremonies; no Deploy, operation replay, policy wildcard, or D04/D05.
PASS="existing-v1-tool-placement-only"
# (basename, principal, namespace, kind, scope, field names, maximum lease; 0 means no native time field)
PIPE={
"enrollment":("enrollment.json",L+"site",LP+"site-v1","gfctl-live-placement-enrollment/1",PASS,"kind scope host_id machine_sha256 firmware_sha256 bundle_sha256 source_sha v1_profile issued expires",86400),
"observation":("observation.json",L+"observation",LP+"observation-v1","gfctl-live-v1-observation/1",PASS,"kind scope host_id machine_sha256 boot_sha256 baseline_sha256 v1_writer schema backup_id backup_manifest_sha256 backup_created restore_verified https_db_verified issued expires",300),
"placement":("approval.json",L+"operation",LP+"operation-v1","gfctl-live-placement-approval/1",PASS,"kind scope host_id machine_sha256 boot_sha256 request_id action plan_sha256 bundle_sha256 before target issued expires writer_authorized activation_authorized",120),
"review":("review.json",S,M+"site-v1",None,None,"schema engine machine_sha256 source sha256",0),
"stage":("approval.json","gf3-hook-approval",M+"stage-approval-v1","gf3-same-host-hook-stage-approval/1","gf3-signed-hook-staging-only","kind scope machine_sha256 firmware_sha256 boot_sha256 source package_sha256 review_sha256 legacy_sha256 writer_authorized install_authorized service_start request issued expires",120),
"startup":("initial.json",S,"gf3-existing-v1-startup-volume-identity-v1","gf3-existing-v1-startup-identity/1","record-existing-gf3-data-only;no-deploy-no-migration-no-control","kind scope request base live issued expires token initial_sha256 already_present",300),
"mirror":("action.json",S,"gfctl-v2-existing-v1-precommission-mirror-v1","gfctl-existing-v1-precold-mirror-change/3","closed-rescue-files-only-place","kind scope request kit source host legacy_sha256 v1_alias_is_symlink enrollment issued expires scheduler_before scheduler_after",300),
"cold":("operator-cold.json","gf3-operator-cold","gf3-same-host-operator-commission-v1","gf3-same-host-cold-commission/3","full-v1-entry;interactive-operators-only;no-deferred-writers","kind scope review menu_sha256 scheduler_sha256 publishing_boot request issued expires",300),
"operator":("admission.json",S,"gf3-same-host-operator-entry-v2","gf3-same-host-operator-entry/2","fixed-local-operator-tty","kind scope operator_command grants_writer machine_sha256 stock_review_sha256 entry_sha256 generation_sha256 source_sha slot_sha256 slot_metadata_sha256",0)}
def need(ok,msg):
    if not ok: raise ValueError(msg)
def dig(raw):return hashlib.sha256(raw).hexdigest()
def pairs(kv):
    d=dict(kv);need(len(d)==len(kv),"Duplicate JSON field");return d
def content(path,limit):
    p=Path(path);s=p.lstat()
    need(stat.S_ISREG(s.st_mode) and not p.is_symlink() and 0<s.st_size<=limit,"Expected a bounded, ordinary local file")
    with p.open("rb") as f:b=f.read(limit+1)
    need(len(b)==s.st_size,"File changed while reading");return b
def inspect_zip(path):
    b=content(path,4<<20);need(dig(b)==INSTALL,"INSTALL file differs from independently audited ZIP")
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        ns=z.namelist();need(len(ns)==len(set(ns))==25,"Wrong ZIP shape")
        m=json.loads(z.read("MANIFEST.json"),object_pairs_hook=pairs)
        need(len(m)==24 and set(ns)==set(m)|{"MANIFEST.json"},"Wrong inventory")
        files={n:z.read(n) for n in m}
        need(all(dig(v)==m[n] for n,v in files.items()),"Member differs from inventory")
    k=json.loads(files["kit/kit.json"],object_pairs_hook=pairs)
    need(dig(files["kit/kit.json"])==KIT and k["source"]==SHA and k["tree"]==TREE and
         k["installation_authorized"] is k["activation_authorized"] is False,"Wrong kit identity/authority")
    return files
def public_bytes(p):
    p=Path(p);need(p.suffix.lower()==".pub","Use only a public .pub file, not a private key")
    pub=content(p,1024).removesuffix(b"\n").removesuffix(b"\r")
    need(b"\n" not in pub and b"\r" not in pub and pub.startswith(b"ssh-ed25519 "),"Expected exactly one public ssh-ed25519 key")
    material=pub.split(b" ",2)[1]
    need(re.fullmatch(rb"[A-Za-z0-9+/]{68}",material),"Invalid Ed25519 public key")
    body=base64.b64decode(material,validate=True)
    need(body[:19]==b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" and len(body)==51,"Invalid key encoding")
    pin="SHA256:"+base64.b64encode(hashlib.sha256(body).digest()).decode("ascii").rstrip("=")
    return b"ssh-ed25519 "+material+b"\n",pin
def doc_for(verb,raw,expected):
    need(re.fullmatch(r"[a-f0-9]{64}",expected) and dig(raw)==expected,"Signed bytes do not match independently reviewed SHA-256")
    d=json.loads(raw,object_pairs_hook=pairs)
    need(isinstance(d,dict) and (json.dumps(d,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")==raw,"Expected exact compact sorted ASCII JSON + LF; do not reserialize")
    name,who,ns,kind,scope,fields,lease=PIPE[verb]
    need(set(d)==set(fields.split()) and (kind is None or d["kind"]==kind) and (scope is None or d["scope"]==scope),"Wrong document kind/scope/fields")
    for k,v in d.items():
        if k.endswith("_sha256") and v is not None:
            need(isinstance(v,str) and re.fullmatch(r"[a-f0-9]{64}",v) and v!="0"*64,"Wrong or empty digest in "+k)
    for k in ("source","source_sha"):
        need(k not in d or d[k]==SHA,"Wrong product SHA")
    for k in ("bundle_sha256","slot_sha256"):
        need(k not in d or d[k]==PYZ,"Wrong passive release")
    for k in ("writer_authorized","activation_authorized","install_authorized","service_start","grants_writer"):
        need(k not in d or d[k] is False,"Unexpected authority")
    need("host_id" not in d or d["host_id"]=="gf-prod-01","Wrong site")
    if lease:
        n=int(time.time())
        need(type(d["issued"]) is int and type(d["expires"]) is int and 0<d["issued"]<=n<d["expires"]<=d["issued"]+lease,"Premature, expired or overlong consent")
    for k in ("request","request_id"):
        if k in d:need(isinstance(d[k],str) and re.fullmatch(r"[a-f0-9]{32}",d[k]) and d[k]!="0"*32,"Invalid request")
    if verb=="enrollment":need(d["v1_profile"]==V1,"Wrong v1")
    if verb=="observation":
        need(d["restore_verified"] is True and d["https_db_verified"] is True and d["v1_writer"]=="v1-only" and
             type(d["backup_created"]) is int and 0<d["backup_created"]<=d["issued"] and int(time.time())-d["backup_created"]<=7200,"Not a current, independently verified restored v1 backup")
    if verb=="placement":need(d["action"]=="place" and d["target"]==PYZ and d["before"] is None,"Only initial exact placement without prior slot")
    if verb=="review":need(type(d["schema"]) is int and d["schema"]==1 and d["engine"]=="gf3-stock-same-host-release-v1" and isinstance(d["sha256"],dict) and set(d["sha256"])==set("menu maintenance prepare engine control".split()),"Wrong site review")
    if verb=="stage":need(d["package_sha256"]==HOOKS,"Wrong hook release")
    if verb=="startup":need(d["base"]["kit"]==KIT and d["base"]["source"]==SHA and d["base"]["volume"]=="gf3-data" and d["base"]["database"]=="SQLite.db" and d["initial_sha256"] is None and d["already_present"]==[None]*3,"Not the first exact volume plan")
    if verb=="mirror":need(d["kit"]==KIT and d["expires"]==d["issued"]+300 and d["scheduler_before"]!=d["scheduler_after"],"Wrong mirror kit, scheduler or lease")
    if verb=="cold":need(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",str(d["publishing_boot"])) and d["publishing_boot"].replace("-","")!="0"*32 and d["expires"]==d["issued"]+300,"Wrong rescue boot or lease")
    if verb=="operator":need(d["entry_sha256"]==ENTRY and d["operator_command"]=="/usr/local/bin/gfctl-v2","Wrong operator entry")
    return d,(name,who,ns,expected)
def kg():
    if os.name=="nt":
        # Use the Windows package, not the current directory or a user-controlled PATH binary.
        import ctypes
        buf=ctypes.create_unicode_buffer(32768)
        n=ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf))
        need(0<n<len(buf),"Cannot locate Windows system directory")
        p=Path(buf.value)/"OpenSSH"/"ssh-keygen.exe"
    else:p=Path("/usr/bin/ssh-keygen")
    need(p.is_file(),"System OpenSSH ssh-keygen with -Y required");return str(p)
def local_owner_key(binary,name,pub):
    # This optional fallback only delegates local, interactive key use to stock OpenSSH.
    # Python never reads, copies or outputs private data.
    key=Path(name).absolute();st=key.lstat()
    need(stat.S_ISREG(st.st_mode) and not key.is_symlink() and st.st_nlink==1 and
         not str(key).lower().endswith(".pub"),"Expected your dedicated local private file, NOT a .pub or symbolic link")
    if os.name!="nt":
        need(st.st_uid==os.geteuid() and not st.st_mode&0o077,"Remove excess access before using the local private file")
    q=subprocess.run([binary,"-y","-f",str(key)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,timeout=100,env={**os.environ,"SSH_ASKPASS_REQUIRE":"never"})
    need(q.returncode==0 and q.stdout.split()[:2]==pub.split(),"OpenSSH key does not correspond to the independently pinned public role")
    return str(key)
def sshsig(binary,pub,who,ns,raw,localkey=None):
    with tempfile.TemporaryDirectory(prefix="gfctl-public-") as tmp:
        tmp=Path(tmp);public=tmp/"only-public.pub";public.write_bytes(pub)
        # No private file exists next to this public copy. The key must already be in the local owner's agent.
        env=os.environ.copy()
        env["SSH_ASKPASS_REQUIRE"]="never"
        proc=subprocess.run([binary,"-Y","sign","-f",localkey or str(public),"-n",ns],input=raw,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=100,env=env)
        need(proc.returncode==0,"OpenSSH signing unavailable; check local agent/key enrollment and OpenSSH support")
        sig=proc.stdout.replace(b"\r\n",b"\n")
        need(sig.startswith(b"-----BEGIN SSH SIGNATURE-----\n") and sig.endswith(b"-----END SSH SIGNATURE-----\n") and len(sig)<=2048,"Invalid detached signature")
        sk=tmp/"value.sig";sk.write_bytes(sig);ak=tmp/"allowed_signers"
        ak.write_bytes((who+' namespaces="'+ns+'" ').encode("ascii")+pub)
        res=subprocess.run([binary,"-Y","verify","-f",str(ak),"-I",who,"-n",ns,"-s",str(sk)],input=raw,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        need(res.returncode==0,"Independent OpenSSH verification failed")
        return sig
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);sub=p.add_subparsers(dest="action",required=True)
    c=sub.add_parser("check");c.add_argument("--zip",required=True)
    for verb in ("package","document"):
        c=sub.add_parser(verb,allow_abbrev=False)
        if verb=="package":c.add_argument("role",choices=BUNDLE);c.add_argument("--zip",required=True)
        else:
            c.add_argument("role",choices=PIPE);c.add_argument("--file",required=True)
            c.add_argument("--expected-sha256",required=True,help="SHA-256 of exact reviewed native bytes, obtained independently")
        c.add_argument("--pub",required=True,help="Independently enrolled public .pub only; agent holds the matching private part")
        c.add_argument("--pin",required=True,help="Independently confirmed OpenSSH fingerprint, SHA256:...")
        c.add_argument("--owner-key-file",help="Optional offline fallback: path to your own local passphrase-protected role key; Python passes only the path to system ssh-keygen, never copies or opens its content")
        c.add_argument("--out",help="New local output directory; required only with --sign")
        c.add_argument("--sign",action="store_true",help="Explicit interactive signing; default is read-only preview")
    a=p.parse_args(argv)
    if a.action=="check":
        inspect_zip(a.zip);print("OK: 24/24 records; unsigned original; no installation/activation authorized.");return
    pub,pin=public_bytes(a.pub);need(a.pin==pin,"Public key does not match independently pinned role fingerprint")
    if a.action=="package":
        files=inspect_zip(a.zip);rows=[(*rec,files["kit/"+rec[0]]) for rec in BUNDLE[a.role]]
    else:
        raw=content(a.file,8192);d,rec=doc_for(a.role,raw,a.expected_sha256)
        print(json.dumps(d,sort_keys=True,ensure_ascii=True,indent=2))
        rows=[(*rec,raw)]
    print("Candidate:",SHA,"\nKey:",pin)
    for name,who,ns,expected,raw in rows:
        need(dig(raw)==expected,"Wrong signed bytes");print(name,who,ns,expected,sep="\n  ")
    if not a.sign:print("PREVIEW ONLY. No signature or file created.");return
    need(sys.stdin.isatty() and sys.stdout.isatty(),"Signing requires a local interactive console")
    need(not any(os.environ.get(k) for k in ("SSH_CONNECTION","SSH_CLIENT","SSH_TTY")) and socket.gethostname().split(".")[0].lower()!="gf-prod-01" and (not hasattr(os,"geteuid") or os.geteuid()!=0),"Never sign on production, through SSH, as root or through agent forwarding")
    need(a.out and not os.path.lexists(a.out),"Use a NEW local destination")
    ack="SIGN "+a.role
    answer=input("Confirm you independently checked ALL facts, evidence, scope, host and issuer. Type "+ack+": ")
    need(answer==ack,"Canceled")
    binary=kg();localkey=local_owner_key(binary,a.owner_key_file,pub) if a.owner_key_file else None;signed={}
    for name,who,ns,expected,raw in rows:
        if a.action=="document":doc_for(a.role,raw,a.expected_sha256)
        signed[name+".sig"]=sshsig(binary,pub,who,ns,raw,localkey)
        if a.action=="document":doc_for(a.role,raw,a.expected_sha256)
    out=Path(a.out);out.mkdir(mode=0o700,parents=False,exist_ok=False)
    for n,s in signed.items():
        with (out/n).open("xb") as f:f.write(s)
    print("Verified",len(signed),"signature(s) in",out,"; no host or installation action.")
if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,EOFError,subprocess.SubprocessError,zipfile.BadZipFile) as e:
        print("STOP:",str(e),file=sys.stderr);sys.exit(2)
