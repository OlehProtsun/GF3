# Release-generated PINS and reused stock Git/CI/OpenSSH helpers appear above.
START_NS="gf3-existing-v1-startup-volume-identity-v1"

def windows_agent_only(key_file, platform):
    # Network/mapped drives or a reparse ancestor are not safe custody for a named key.
    # The stock native agent accepts the enrolled public identity and never exports a private key.
    need(not (platform=="nt" and key_file is not None),"on Windows use the local enrolled OpenSSH agent; do not pass a private-key path")

def physical_pair(v,*,inode=True):
    return type(v) is list and len(v)==2 and all(type(x) is int and x>=0 for x in v) and (not inode or v[1]>0)

def initial_identity(evidence,pub,pins,machine,binary,now):
    e=Path(evidence);raw=data(e/"initial.json",8192);sig=data(e/"initial.json.sig",2048)
    check_sig(binary,pub["site"],"gf3-hook-site",START_NS,raw,sig)
    d=obj(raw,True);rep=obj(data(e/"preflight.json",256<<10))
    need(set(d)=={"kind","scope","request","base","live","issued","expires","token","initial_sha256","already_present"}
         and d["kind"]=="gf3-existing-v1-startup-identity/1" and d["scope"]=="record-existing-gf3-data-only;no-deploy-no-migration-no-control"
         and hx(d["request"],32) and d["initial_sha256"] is None and d["already_present"]==[None,None,None] and hx(d["token"],32)
         and pos(d["issued"]) and type(d["expires"]) is int and d["issued"]<=now and d["expires"]==d["issued"]+300,
         "not the separately signed ORIGINAL existing-v1 enrollment; its old lease is not a new authorization")
    base=d["base"];live=d["live"];h=rep["checks"]["identity"]["value"]["managed"]
    need(set(base)==set("kit source machine firmware volume database local stock trusted_parent_inode passive_generation passive_slot".split())
         and base["kit"]==pins["kit_sha256"] and base["source"]==pins["tool_source"] and base["machine"]==machine==h["machine_sha256"]
         and hx(machine,64) and hx(base["firmware"],64) and base["firmware"]==h["firmware_sha256"]
         and base["volume"]=="gf3-data" and base["database"]=="SQLite.db"
         and base["stock"]==sha(canon(rep["stage_inputs"]["stock"]))==rep["legacy_sha256"]
         and base["passive_slot"]==pins["passive_sha256"] and re.fullmatch("gen-[a-f0-9]{64}",base["passive_generation"])
         and physical_pair(base["trusted_parent_inode"]),"signed site identity does not match the observed host or exact new installer")
    local=base["local"]
    need(set(local)=={"volume_inode","database_inode","volume_owner","database_owner"}
         and physical_pair(local["volume_inode"]) and physical_pair(local["database_inode"])
         and local["volume_inode"]!=local["database_inode"] and local["volume_inode"][0]==local["database_inode"][0]
         and physical_pair(local["volume_owner"],inode=False) and physical_pair(local["database_owner"],inode=False),
         "invalid signed volume/database physical identity")
    need(type(live) is dict and set(live)=={"boot","docker","scheduler"} and hx(live["boot"],64) and hx(live["scheduler"],64)
         and type(live["docker"]) is dict and set(live["docker"])=={"container","image","started","socket_inode"}
         and hx(live["docker"]["container"],64) and live["docker"]["image"]=="sha256:845321b12de76c3c96e680caacdf73894db44484e9f980de5003398764577f81"
         and physical_pair(live["docker"]["socket_inode"]),"signed baseline does not belong to the approved legacy application")
    return sha(raw)

def source_ci():
    # The first fixed candidate is narrow. A feature-branch/PR/isolated run, or
    # a different tip made by merging, can never sign for this target.
    meta=gh("");b=gh("branches/PROD2")
    need(meta.get("id")==1086715477 and meta.get("full_name")==REPO and b.get("name")=="PROD2" and b.get("protected") is True
         and b.get("commit",{}).get("sha")==PINS["target"] and b["commit"].get("commit",{}).get("tree",{}).get("sha")==PINS["target_tree"],
         "no exact protected PROD2 candidate; never use a fixture or LAB run")
    return ci(PINS["target"])

def evidence(a):
    change=inspect(a.repo,a.kit,PINS)
    pub,fps,machine=enrollment(globals(),a.evidence,a.keys,PINS)
    binary=kg()
    anchor=initial_identity(a.evidence,pub,PINS,machine,binary,int(time.time()))
    run=source_ci()
    return change,pub,fps,machine,anchor,run

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);sub=p.add_subparsers(dest="action",required=True)
    for name in ("inspect","check","sign"):
        q=sub.add_parser(name,allow_abbrev=False);q.add_argument("--repo",type=Path,default=Path.cwd())
        q.add_argument("--kit",type=Path,required=True)
        if name!="inspect":
            q.add_argument("--keys",type=Path,required=True,help="Owner's independently installed public role pins.json and seven public keys; NOT supplied by the production host")
            q.add_argument("--evidence",type=Path,required=True,help="Approved preflight.json + unchanged site-signed initial.json and initial.json.sig")
        if name=="sign":
            q.add_argument("--out",type=Path,required=True);q.add_argument("--owner-key-file",type=Path,help="POSIX only: optional dedicated owner-local OpenSSH key instead of agent. Windows uses the local agent only.")
    a=p.parse_args()
    if a.action=="inspect":
        d=inspect(a.repo,a.kit,PINS);print("Offline exact APP / TOOL / hooks / 13 paths verified. No host, CI or grant.",d["target"],PINS["tool_source"]);return
    if a.action=="sign":
        windows_agent_only(a.owner_key_file,os.name);owner_tty()
    old=evidence(a);change,pub,fps,machine,anchor,run=old
    print("APP:",PINS["target"],"TOOL:",PINS["tool_source"],"Canonical CI:",run["run"],"attempt",run["attempt"])
    print("Site anchor SHA-256:",anchor,"Approval key:",fps["approval"])
    if a.action=="check":
        print("Evidence checked; no grant, install, upload or deployment.");return
    out=a.out.absolute();need(not os.path.lexists(out) and out.parent.is_dir() and not str(out).startswith(("//","\\\\")),"expected NEW local private output directory")
    now=int(time.time());expires=now+1800
    raw=grant(change,machine,run,now,expires)
    print("Only this exact transition on the bound host. Expires (UTC epoch):",expires,"JSON SHA-256:",sha(raw))
    need(input("Підписати одноразовий перший перехід? Введіть ТАК: ")=="ТАК","canceled")
    def unchanged():
        need(now<=int(time.time())<expires-60 and evidence(a)==old,"stored site enrollment, CI or owner material changed, or near expiry; no grant")
    unchanged();binary=kg();key=local_owner_key(binary,a.owner_key_file,pub["approval"]) if a.owner_key_file else None
    sig=sshsig(binary,pub["approval"],WHO,NS,raw,key)
    check_sig(binary,pub["approval"],WHO,NS,raw,sig);unchanged()
    # Publish the already verified signature first. Neither the host nor the
    # transfer procedure accepts a lone unsigned/incomplete pair.
    out.mkdir(mode=0o700,parents=False,exist_ok=False)
    for name,body in (("first-transition.json.sig",sig),("first-transition.json",raw)):
        with os.fdopen(os.open(out/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as s:
            s.write(body);s.flush();os.fsync(s.fileno())
    print("Verified local first-transition.json and .sig saved; nothing uploaded/applied. No recurring signing for daily Deploy.")

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,TimeoutError,TypeError,EOFError,subprocess.SubprocessError) as e:
        print("FIRST-SSH HOLD:",str(e)[:250],file=sys.stderr);sys.exit(3)
