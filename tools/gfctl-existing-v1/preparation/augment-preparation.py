#!/usr/bin/python3 -ISB
"""Build a narrow, offline A4–A6 owner PREPARATION overlay from an independently checked repin+ACL stage.
No production host, Docker, credentials, source mutation, signing or external processes.
Writes new directories only. Executable helper files remain standalone for streaming or owner-local signing.
"""
import argparse, ast, hashlib, json, os, re, stat
from pathlib import Path
HERE=Path(__file__).absolute().parent
BASE_INPUT_PINS={"pre":"d7469695983fee862dc035f5850af7485b1eaf984b82469ea184d8e995093365",
                 "draft":"3f541022081c42fa0fd58be86a098e7c93a997c02a781161ac15e8e2911d090d",
                 "first":"40a64eb0c3939cb18e5d07016fce8ec65eade28afd0a63522d8628bf0be04d0e"}
def need(v,msg):
    if not v:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(d):return (json.dumps(d,sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")
def fixed_dir(p):
    p=p.absolute()
    need(".." not in p.parts and all(stat.S_ISDIR(q.lstat().st_mode) for q in (*p.parents,p)),"expected real local directories")
    return p
def read(p,lim=150000):
    fixed_dir(p.parent);fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        a=os.fstat(fd)
        need(stat.S_ISREG(a.st_mode) and a.st_nlink==1 and 0<a.st_size<=lim and os.path.samestat(a,p.lstat()),"not a bounded regular input")
        b=f.read(lim+1);stamp=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mode,s.st_ctime_ns,s.st_mtime_ns)
        need(len(b)==a.st_size and stamp(a)==stamp(os.fstat(fd))==stamp(p.lstat()),"input changed")
    return b
def put(out,n,b):
    p=out/n;p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with p.open("xb") as f:f.write(b)
def one(s,a,b):
    need(s.count(a)==1,"source anchor not unique; independent review required: "+a[:80]);return s.replace(a,b)
def normalized(src,tool,which):
    u=src.replace(tool,"{EXACT_TOOL_SHA}").replace(tool[:7],"{SHORT}")
    if which=="first":
        for k in ("REVIEW_SHA","COMMON_SHA"):
            u=re.sub("(?m)^"+k+"='[0-9a-f]{64}'$",k+"='{EXACT_PIN}'",u,count=1)
    need(sha(u.encode())==BASE_INPUT_PINS[which],"unreviewed "+which+" code; stop before modifying")
def receipt_fixture():
    return {"daily_docker_store":{"state":"PASS","value":{"driver_type":"io.containerd.snapshotter.v1","target_descriptor_verified":False}},
            "stock_lock_pair":{"state":"PASS","value":{"trusted_inodes":2,"identity_sha256":"a"*64,"observed_idle":True,"not_a_fence":True}},
            "install_parent_acl":{"state":"PASS","value":{"path":"/opt","access_acl_absent":True,"default_acl_absent":True,"root_owned_and_not_group_other_writable":True}}}
def patches(draft,pre,first):
    extra=read(HERE/"stock-observation.inc.py").decode()+"\n\n"
    check=read(HERE/"checked-owner-report.inc.py").decode()+"\n\n"
    pre=one(pre,"def queues():",extra+"def queues():")
    pre=one(pre,'"/boot","/var/lib/dpkg","/opt","/var/lib/docker"','"/boot","/var/lib/dpkg","/opt","/opt/gfctl-v2-live-tool","/opt/gfctl-v2-operator","/var/lib/docker"')
    pre=one(pre,'        section("install_parent_acl",install_parent_acl)','        section("install_parent_acl",install_parent_acl)\n        section("existing_layout_metadata",layout_observation,False)')
    pre=one(pre,'("publisher","site","approval","operator-cold","startup-profile")','("publisher","site","approval","operator-cold","startup-profile","startup-qualification")')
    i=pre.index("    lock_rows=read(",pre.index("def queues():"))
    j=pre.index("    must(not any(present(p) for p in STATE)",i)
    pre=pre[:i]+pre[j:]
    pre=one(pre,',"existing_stock_lock_inodes_examined":locks','')
    pre=one(pre,'        app=section("docker_bindings",lambda:apps(rev))','''        app=section("docker_bindings",lambda:apps(rev))
        store=section("daily_docker_store",daily_docker_store)
        locks=section("stock_lock_pair",stock_lock_pair)''')
    pre=one(pre,'            must(app is not None and apps(rev)==app,','''            must(store is not None and daily_docker_store()==store,"docker-store-changed-or-unverified")
            must(locks is not None and stock_lock_pair()==locks,"stock-lock-inodes-changed-or-unverified")
            must(app is not None and apps(rev)==app,''')
    pre=one(pre,'"stock_signed_inspect_and_all_phase_gates",','"real_target_manifest_descriptor_and_verified_image_identity_not_checked_by_preflight","checked_snapshot_not_a_lock_or_writer_fence","stock_signed_inspect_and_all_phase_gates",')
    draft=one(draft,'need((group,pin) not in seen,','need(pin not in seen,')
    draft=one(draft,'seen[group,pin]=role','seen[pin]=role')
    draft=one(draft,'        if role=="managed-site":','''        if role=="managed-publisher":
            keys["managed/startup-qualification"]=b'gf3-managed-startup-publisher namespaces="gf3-single-host-startup-qualification-v1" '+pub
        if role=="managed-site":
            keys["managed/startup-profile"]=b'gf3-managed-startup-site namespaces="gf3-single-host-managed-startup-v1" '+pub''')
    draft=one(draft,'    if len(set(rows.values()))!=len(rows):\n        print("REVIEW cross-group key reuse independently; never collapse issuer, witness and approver duties.")','    need(len(seen)==7,"All seven independently enrolled public role keys must be distinct")')
    draft=one(draft,"def stage(d,m):",check+"def stage(d,m):")
    i=draft.index('    acl=d["checks"].get("install_parent_acl")');j=draft.index('    need(d["kind"]',i)
    draft=draft[:i]+"    checked_readiness_inputs(d)\n"+draft[j:]
    first=one(first,"def enrollment(h,evidence,keys,pins):",check+"def enrollment(h,evidence,keys,pins):")
    original="""    for r in ('approval','site','publisher'):
        pub[r],finger[r]=h['public_bytes'](keys/('managed-'+r+'.pub'));need(roster.get('managed-'+r)==finger[r],'public role fingerprint differs from independently enrolled roster')"""
    first=one(first,original,"""    seven=('managed-approval','managed-site','managed-publisher','passive-release','passive-site','passive-observation','passive-operation')
    need(set(roster)==set(seven),"all seven independently enrolled public roles required")
    observed={}
    for role in seven:
        material,fp=h['public_bytes'](keys/(role+'.pub'))
        need(fp==roster[role] and fp not in observed.values(),"unverified or reused public role key")
        observed[role]=fp
        if role.startswith('managed-'):
            r=role[8:];pub[r]=material;finger[r]=fp
    # Frozen exact initial preflight binds identity; current_site separately verifies current boot/release.""")
    first=one(first,"    need(old.get('candidate') in (OLD_TOOL,pins['tool_source']) and","    checked_readiness_inputs(old)\n    need(old.get('candidate')==pins['tool_source'] and")
    first=one(first,"    # Host still independently revalidates", """    need(q.get('id_semantics')=='descriptor-platform-id' and ids[0]==ids[1],
         'this qualified delivery route requires the exact OCI platform descriptor; no daemon switch')
    # Host still independently revalidates""")
    return draft,pre,first
def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);p.add_argument('--acl',type=Path,required=True,help="post-repin ACL preparation and suites");p.add_argument('--base',type=Path,required=True,help="matching pre-ACL repin suites including first-transition tests");p.add_argument('--expect-tool',required=True);p.add_argument('--expect-inner-sha256',required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args();acl=fixed_dir(a.acl);base=fixed_dir(a.base);out=a.out.absolute();fixed_dir(out.parent)
    need(not os.path.lexists(out),"output must be a NEW directory")
    tool=a.expect_tool;pin=a.expect_inner_sha256
    need(re.fullmatch("[a-f0-9]{40}",tool) and re.fullmatch("[a-f0-9]{64}",pin) and tool!="0"*40 and pin!="0"*64,"full independently reviewed identifiers required")
    name="gf3-prod-preflight-"+tool[:7]+".py";meta=json.loads(read(acl/"PREVIEW.json"));acldelta=json.loads(read(acl/"ACL-DELTA.json"));kit=base/("PREVIEW-INSTALL-"+tool[:7]+".zip")
    need(meta["tool_source"]==acldelta["tool"]==tool and meta["do_not_install"] is True and meta["activation_authorized"] is meta["production_install_authorized"] is False
         and sha(read(kit,4<<20))==meta["preview_install_sha256"]==acldelta["inner_preview_sha256"]==pin,"wrong inner kit/pins/scope")
    prep=acl/"preparation-preview";s=acl/"suites";ft=base/"first-transition"
    roster={"00-START-HERE.uk.md","draft-install.py","owner-sign.py","verify-local-v1-restore.py",name,
            "first-transition/first-transition-release.json","first-transition/first-transition-owner.py","first-transition/owner-sign-shared.py","tool-update/TOOL-UPDATE.uk.md","tool-update/tool-view-owner.py"}
    sums={}
    for line in read(prep/"SHA256SUMS.txt").decode("ascii").splitlines():
        h,n=line.split("  ",1);need(n in roster and n not in sums and re.fullmatch("[a-f0-9]{64}",h),"unexpected preparation manifest");sums[n]=h
    need(sums.keys()==roster,"incomplete preparation manifest")
    raw={n:read(prep/n) for n in roster}
    need(all(sha(b)==sums[n] for n,b in raw.items()) and raw[name]==read(s/name) and raw["draft-install.py"]==read(s/"draft-install.py")
         and sha(raw[name])==acldelta["new_preflight_sha256"]==meta["preflight_sha256"] and sha(raw["draft-install.py"])==acldelta["new_draft_sha256"],
         "incorrect inherited preparation bytes")
    f="first-transition/first-transition-owner.py";seal=raw["first-transition/first-transition-release.json"];common=raw["first-transition/owner-sign-shared.py"]
    need(raw[f]==read(ft/"first-transition-owner.py") and common==raw["owner-sign.py"] and
         "REVIEW_SHA='"+sha(seal)+"'" in raw[f].decode() and "COMMON_SHA='"+sha(common)+"'" in raw[f].decode() and
         json.loads(seal)["tool_source"]==tool,"unbound first-transition helpers")
    pr=raw[name].decode();dr=raw["draft-install.py"].decode();fi=raw[f].decode()
    for k,b in (("pre",pr),("draft",dr),("first",fi)):normalized(b,tool,k)
    dr,pr,fi=patches(dr,pr,fi)
    # Update synthetic POSITIVE fixtures for the now-required observations, never a production witness.
    tpre=read(s/"test-gf3-prod-preflight.py").decode();td=read(s/"test-draft-offline.py").decode();tft=read(ft/"test-first-transition-owner.py").decode()
    fx=receipt_fixture();tprefix=', '.join('("'+k+'",'+repr(fx[k]["value"])+')' for k in ("stock_lock_pair","daily_docker_store"))
    tpre=one(tpre,'("toolkit",{}),("queues",{})',tprefix+',("toolkit",{}),("queues",{})')
    td=one(td,';pfpin=write(pfr,pf_base);rv=t/"review"', ';pf_base["checks"].update('+repr(fx)+');pfpin=write(pfr,pf_base);rv=t/"review"')
    tft=one(tft,"        (c.keys/'pins.json').write_bytes",'''        for role in ('passive-release','passive-site','passive-observation','passive-operation'):
            k=c.d/('SYNTHETIC-'+role);run('/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-C','nonproduction-'+role,'-f',str(k))
            pubfile=c.keys/(role+'.pub');shutil.copyfile(str(k)+'.pub',pubfile);finger[role]=c.h['public_bytes'](pubfile)[1];k.unlink()
        (c.keys/'pins.json').write_bytes''')
    tft=one(tft,"'candidate':m.OLD_TOOL","'candidate':c.pins['tool_source']")
    tft=one(tft,";(c.e/'preflight.json').write_bytes(m.canon(pf));c.pf=pf",";pf['checks'].update("+repr(fx)+");(c.e/'preflight.json').write_bytes(m.canon(pf));c.pf=pf")
    tft=one(tft,'    def test22_existing_destination_not_touched(self):',"""    def test23_integrated_route_refuses_signed_classic_config_identity(self):
        q={**self.q,'id_semantics':'config-id-match','release_image_id':self.q['config_digest']}
        qb=m.canon(q);profile={**self.dsite,'qualification_sha256':m.sha(qb)};pb=m.canon(profile)
        with contextlib.ExitStack() as st:
            for name,raw,role,who,ns in (('qualification',qb,'publisher',m.PUB_ID,m.PUB_NS),('profile',pb,'site',m.SITE_ID,m.SITE_NS)):
                st.enter_context(self.replaced(self.e/(name+'.json'),raw))
                st.enter_context(self.replaced(self.e/(name+'.json.sig'),self.h['sshsig'](self.h['kg'](),self.pub[role],who,ns,raw,self.private[role])))
            with self.assertRaisesRegex(ValueError,'exact OCI platform descriptor'):self.site()
    def test22_existing_destination_not_touched(self):""")
    for py in (pr,dr,fi,tpre,td,tft):ast.parse(py)
    before={n:sha(raw[n]) for n in (name,"draft-install.py",f)}
    raw.update({name:pr.encode(),"draft-install.py":dr.encode(),f:fi.encode(),
                "first-transition/first-publisher-handoff.py":read(HERE/"first-publisher-handoff.py"),
                "CLEAN-V1-RUNBOOK.uk.md":read(HERE/"CLEAN-V1-RUNBOOK.uk.md")})
    raw["00-START-HERE.uk.md"]+=("\n**A4–A6.** Шлях з існуючого v1 до першого [11], зупинки й межі: [CLEAN-V1-RUNBOOK.uk.md](CLEAN-V1-RUNBOOK.uk.md). Старий preflight без двох нових секцій, історичний SHA TOOL або повторення одного public key між ролями не приймати. Нічого не змінювати на production без окремого погодження.\n").encode()
    raw["SHA256SUMS.txt"]="".join(sha(b)+"  "+n+"\n" for n,b in sorted(raw.items())).encode()
    receipt={"kind":"gfctl-owner-readiness-overlay/1","tool_source":tool,"inner_zip_sha256":pin,"unchanged_inner_zip":True,"do_not_install":True,
             "production_install_authorized":False,"activation_authorized":False,"old_helpers":before,"new_helpers":{n:sha(raw[n]) for n in before},
             "readme_sha256":sha(raw["CLEAN-V1-RUNBOOK.uk.md"]),"first_custody_sha256":sha(raw["first-transition/first-publisher-handoff.py"]),"preparation_sums_sha256":sha(raw["SHA256SUMS.txt"])}
    os.umask(0o077);out.mkdir(mode=0o700)
    for n,b in raw.items():put(out,"preparation-preview/"+n,b)
    for n,b in ((name,pr.encode()),("draft-install.py",dr.encode()),("test-gf3-prod-preflight.py",tpre.encode()),("test-draft-offline.py",td.encode()),("owner-sign.py",common)):
        put(out,"suites/"+n,b)
    for n,b in (("first-transition-owner.py",fi.encode()),("test-first-transition-owner.py",tft.encode()),("first-transition-release.json",seal),("owner-sign-shared.py",common)):
        put(out,"first-transition/"+n,b)
    put(out,"READINESS-DELTA.json",canon(receipt));print(json.dumps(receipt,sort_keys=True))
if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:raise SystemExit("REFUSED: "+str(e))
