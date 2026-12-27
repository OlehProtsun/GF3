# Packaged with the reviewed stock OpenSSH/initial enrollment primitives and exact release PINS.
# No GitHub operation, native Ubuntu requirement or production credential.
MANAGED_SCOPE=["rollback-retained-same-schema"]
KERNEL_PATH=".github/workflows/gfctl-release-publisher.yml"

def management_inputs(a, now):
    inspect(a.repo,a.kit,PINS)
    pub,fps,machine=enrollment(globals(),a.evidence,a.keys,PINS)
    anchor=initial_identity(a.evidence,pub,PINS,machine,kg(),now)
    # Recreate stock commissioning's final review independently, not from an unverified host review hash.
    hooks=obj(data(a.kit/"hooks-manifest.json",16384),True)
    baseline=obj(data(a.evidence/"preflight.json",256<<10))["stage_inputs"]["stock"]
    hashes={role:hooks["payload"][role]["sha256"] for role in ("control","engine","prepare")}
    wrapper=b'#!/bin/sh\nexec /usr/bin/python3 -I -S -B /usr/local/libexec/gf3/gf3_same_host_control.py run-v1-menu "$@"\n'
    refs={"schema":1,"engine":"gf3-stock-same-host-release-v1","source":PINS["tool_source"],
          "sha256":{**hashes,"maintenance":baseline["maintenance"],"menu":sha(wrapper)},"machine_sha256":machine}
    need(all(hx(v,64) for v in refs["sha256"].values()),"invalid independently measured stock component")
    pol=obj(data(a.issuer_policy,8192))
    need(type(pol) is dict and set(pol)=={"schema","repository_id","image_name","publisher_sha"} and type(pol["schema"]) is int and pol["schema"]==1
         and pol["repository_id"]==1086715477 and hx(pol["publisher_sha"],40) and type(pol["image_name"]) is str and len(pol["image_name"])<=160 and
         re.fullmatch(r"ghcr\.io/olehprotsun/[a-z0-9]+(?:[._-][a-z0-9]+)*",pol["image_name"]),"invalid reviewed single-repository issuer policy")
    need(git(a.repo,"rev-parse","--verify",pol["publisher_sha"]+"^{commit}").decode("ascii").strip()==pol["publisher_sha"],"unavailable pinned publisher commit")
    kernel=git(a.repo,"cat-file","blob",pol["publisher_sha"]+":"+KERNEL_PATH)
    root=data(a.trusted_root,512<<10)
    need(0<len(kernel)<=128<<10 and hx(a.trusted_root_sha256,64) and sha(root)==a.trusted_root_sha256,"wrong independent public trust root or issuer bytes")
    pins={"review":sha(canon(refs)[:-1]),"machine":machine,"site_anchor_sha256":anchor,"policy_sha256":sha(canon(pol)[:-1]),
          "tool_slot_sha256":PINS["passive_sha256"],"issuer_kernel_sha256":sha(kernel),"sigstore_root_sha256":sha(root)}
    return pins,pub,fps,root

def main():
    p=argparse.ArgumentParser(description="One-time dual-owner, bound same-schema rollback of the last two daily GF3 releases. Never installs, deploys or uploads.",allow_abbrev=False)
    p.add_argument("action",choices=("check","sign"));p.add_argument("--repo",type=Path,default=Path.cwd())
    for n in ("evidence","keys","kit","issuer-policy","trusted-root"):p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--trusted-root-sha256",required=True,help="SHA-256 supplied independently by the owner from the reviewed public root, never by the production host")
    p.add_argument("--out",type=Path);p.add_argument("--valid-days",type=int,default=365,choices=range(1,367),metavar="1..366")
    for role in ("site","publisher"):p.add_argument("--"+role+"-key-file",type=Path,help="Optional POSIX private key; on Windows use local OpenSSH agent")
    a=p.parse_args()
    for path in (a.site_key_file,a.publisher_key_file):windows_agent_only(path,os.name)
    now=int(time.time());saved=management_inputs(a,now);pins,pub,fps,root=saved
    body={"kind":"gfctl-same-host-daily-management/1","scope":MANAGED_SCOPE,"issued":now,"expires":now+a.valid_days*86400,**pins}
    raw=canon(body)
    print("Sole authority: independently verified, immediately previous installed image, unchanged EF schema, matching immutable receipt and tested restore. No DB rewind, pricing, deploy or publish authority.")
    print("Site / publisher fingerprints:",fps["site"],fps["publisher"],"Tool:",PINS["tool_source"],"Scope:",MANAGED_SCOPE[0],"Validity (days):",a.valid_days)
    if a.action=="check":print("Read-only verification complete. Nothing signed or installed.");return
    owner_tty();need(a.out is not None,"new local private output directory is required")
    out=a.out.absolute();need(not os.path.lexists(out) and out.parent.is_dir() and not str(out).startswith(("//","\\\\")),"expected new private local directory")
    need(input("Підтвердити лише локальний безпечний rollback цих перевірених релізів? Введіть ТАК: ")=="ТАК","canceled")
    def unchanged():need(now<=int(time.time())<now+300 and management_inputs(a,int(time.time()))==saved,"inputs changed, timed out or clock reversed")
    unchanged();binary=kg();signatures={}
    for role in ("site","publisher"):
        who="gfctl-ssh-management-"+role;ns=who+"-v1";path=getattr(a,role+"_key_file")
        key=local_owner_key(binary,path,pub[role]) if path else None
        sig=sshsig(binary,pub[role],who,ns,raw,key);check_sig(binary,pub[role],who,ns,raw,sig);signatures["management."+role+".sig"]=sig
    unchanged();out.mkdir(mode=0o700,parents=False,exist_ok=False)
    for name,val in (*signatures.items(),("trusted-root.jsonl",root),("management.json",raw)):
        with os.fdopen(os.open(out/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as stream:
            stream.write(val);stream.flush();os.fsync(stream.fileno())
    print("Verified local public files saved; no host was contacted. Both private keys remain with the owner.")

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,TimeoutError,TypeError,EOFError,subprocess.SubprocessError) as e:
        print("MANAGEMENT ENROLLMENT HOLD:",str(e)[:250],file=sys.stderr);sys.exit(3)
