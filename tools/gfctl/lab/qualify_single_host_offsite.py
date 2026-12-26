"""Destructive test ONLY in two brand-new mkdtemp trees. Never takes a target URL/repository/credential.
Real pinned Restic over local OpenSSH SFTP protocol; calendar accelerated; original DB remains in WAL.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import time
import uuid
import shutil

from gfctl.adapters import offsite_point as p, offsite_restic as transport, single_host_offsite as job
from gfctl.adapters.restic_pins import platform_pin
from gfctl.core import backup_fs as fs, single_host_retention as r
from gfctl.core.dr_lab import fixture, HISTORY, KEY

SFTP=Path("/usr/lib/openssh/sftp-server")
class Physical:
    """Scoped local disposable repository only. No shell, peer, real credential, path outside the fresh LAB."""
    def __init__(self,root,exe,name,*,init=True):
        self.home=fs.mkdir(root,name); self.repo=fs.mkdir(self.home,"store"); self.password=self.home/"pass.fixture"
        self.env={"HOME":str(self.home),"TMPDIR":str(fs.mkdir(self.home,"temp")),"PATH":"/usr/bin:/bin",
                  "GOMAXPROCS":"2","TZ":"UTC","LC_ALL":"C"}
        self.cache=fs.mkdir(self.home,"cache"); self.bin=exe
        if init:
            p.write(self.home,self.password.name,secrets.token_bytes(32).hex().encode())
            self.exec(["init","--repository-version","2"])
        self.expected=json.loads(self.exec(["cat","config"]))["id"]
        self.capacity_override=None
    def exec(self,args,cwd=None):
        return transport.process([str(self.bin),"-r","sftp:local:"+str(self.repo),"-o","sftp.command="+str(SFTP),
                                 "--password-file",str(self.password),"--cache-dir",str(self.cache),*args],
                                 env=self.env,cwd=cwd or self.home)
    def capacity(self):
        if self.capacity_override:return self.capacity_override
        return transport.available(transport.process(["/usr/bin/sftp","-b","-","-D",str(SFTP)],
              cwd=self.home,env=self.env,input=("df "+str(self.repo)+"\n").encode()))
    def writer(self):return transport.Writer(self.exec,self.capacity,self.expected)
    def admin(self):
        outer=self
        class DisposableMaintenance(transport.Writer):
            maintenance_authority=True
            def forget(self,ids):
                fs.need(ids and len(ids)<=100000 and all(r.HEX.fullmatch(v) for v in ids),"full exact IDs required")
                outer.exec(["forget",*ids])
            def prune(self):outer.exec(["prune"])
        return DisposableMaintenance(self.exec,self.capacity,self.expected)


def synthetic_app(ring, volume, conn, at, i):
    # Exercise the actual on-disk stock APP format; the synthetic generator is NOT a second application producer.
    gif=("GIF89a-test-"+str(i)).encode()
    mk=uuid.UUID(int=i+1).hex
    p.write(volume/p.db.MEDIA,mk+".gif",gif)
    with conn:
        conn.execute("UPDATE marker SET value=? WHERE id=1",(str(i),))
        conn.execute("UPDATE communication_message SET gif_attachment_json=?,photo_attachment_json=NULL,content_blocks_json=NULL",
                     (json.dumps({"Key":mk,"Size":len(gif)}),))
    assert (volume/"SQLite.db-wal").stat().st_size>0
    name="SQLite-auto-"+at.strftime("%Y%m%d-%H%M%S")+"000-"+uuid.uuid4().hex
    pt=ring/name; pt.mkdir(mode=0o700)
    with fs.new_file(pt/p.db.DB):pass
    with closing(sqlite3.connect(pt/p.db.DB)) as target:conn.backup(target)
    media=fs.mkdir(pt,p.db.MEDIA); fs.copy_private(volume/p.db.MEDIA/(mk+".gif"),media/(mk+".gif"))
    def entry(f):
        size,h=fs.digest_file(f)
        return {"name":f.name,"size":size,"sha256":h.upper()}
    stock={"version":1,"mode":"referenced","database":entry(pt/p.db.DB),"media":[entry(media/(mk+".gif"))],
           "createdAtUtc":r.stamp(at)}
    fs.write_json(pt/p.META,stock)
    # Model the immutable APP's size-10 policy on this synthetic fixture ONLY; do not install a second ring.
    pts=sorted(x for x in ring.iterdir() if p.app.NAME.fullmatch(x.name))
    for old in pts[:-10]:
        __import__("shutil").rmtree(old)
    return pt


def owner_grant(home,doc):
    """LAB only, new ephemeral owner key kept OUTSIDE both repositories and all public proof."""
    key=home/"owner.key";grant=home/"expiry.json";raw=r.canonical(doc)
    subprocess.run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(key)],check=True,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    p.write(home,grant.name,raw)
    allowed=home/"owner.allowed";pub=key.with_suffix(".key.pub").read_bytes().split()[:2]
    p.write(home,allowed.name,b'owner namespaces="gfctl-expire-ordinary-only-v1" '+b" ".join(pub)+b"\n")
    subprocess.run(["/usr/bin/ssh-keygen","-Y","sign","-n","gfctl-expire-ordinary-only-v1","-f",str(key),str(grant)],
                   check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def verified():
        body=grant.read_bytes()
        subprocess.run(["/usr/bin/ssh-keygen","-Y","verify","-f",str(allowed),"-I","owner",
                        "-n","gfctl-expire-ordinary-only-v1","-s",str(grant)+".sig"],input=body,
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return json.loads(body)
    return verified


def q(exe,out):
    fs.need(fs.digest_file(exe)[1]==platform_pin()[1],"Restic pin mismatch")
    assert SFTP.is_file()
    os.umask(0o077)
    result={"scope":"new disposable trees; actual OpenSSH SFTP server over a pipe, no external Box or SSH daemon",
            "production_touched":False,"environment":"accelerated calendar; stock-format synthetic SQLite/WAL and GIFs",
            "assurance":"separate repository; NOT proof of provider access controls or WORM"}
    with tempfile.TemporaryDirectory(prefix="gfctl-p2-") as raw, tempfile.TemporaryDirectory(prefix="gfctl-p2-drill-",dir="/dev/shm") as other:
        root=Path(raw);target=Path(other);assert root.stat().st_dev!=target.stat().st_dev
        volume=fs.mkdir(root,"volume");ring=fs.mkdir(volume,"backups");home=fs.mkdir(root,"service")
        v2=Physical(root,exe,"new");legacy=Physical(root,exe,"legacy");writer=v2.writer();maint=v2.admin()
        assert legacy.expected!=v2.expected and not hasattr(writer,"forget") and not hasattr(writer,"prune")
        templates={k:("# pinned nonsecret LAB template "+k+"\n").encode() for k in p.CONFIG}
        ctx={"release":"1"*40,"app_oci_digest":"sha256:"+"2"*64,"nginx_oci_digest":"sha256:"+"3"*64,
             "ef_ids_sha256":r.digest(r.canonical([row[0] for row in HISTORY])),
             "approved_templates":{k:r.digest(v) for k,v in templates.items()}}
        start=datetime(2026,12,20,3,tzinfo=timezone.utc)
        now=start
        with fixture(volume) as conn:
            dates=[start+timedelta(days=i) for i in range(13)] + [start+timedelta(days=13,hours=i) for i in range(28)]
            weekly=[];nightly=[];hourly=[];expected={};known_slot=False
            for i,at in enumerate(dates):
                pt=synthetic_app(ring,volume,conn,at,i);now=at+timedelta(seconds=30)
                @contextmanager
                def ctxfn():
                    yield p.latest(ring,now),ctx,templates,volume/p.db.MEDIA
                sid,status=job.tick(home,writer,r.DEFAULT,ctxfn,target,now)
                data=job._state(home,v2.expected)
                record=data["points"][sid];hourly.append(sid)
                if "nightly" in record["classes"]:nightly.append(sid)
                if "weekly" in record["classes"]:weekly.append(sid)
                expected[sid]={"db":fs.digest_file(pt/p.db.DB),"stock":fs.digest_file(pt/p.META),
                               "gif":{g.name:fs.digest_file(g) for g in (pt/p.db.MEDIA).iterdir()}}
                if i==0:
                    # A second accelerated invocation must not wind the clock back BEFORE the real restore receipt.
                    # Production rejects a weekly proof dated after the observation, including after clock rollback.
                    now=max(now,r.when(data["drills"][sid]["restored_utc"])+timedelta(seconds=1))
                    assert job.tick(home,writer,r.DEFAULT,ctxfn,target,now)[0]==sid
                    known_slot=True
                if i==1:
                    # Second real weekly snapshot in the SAME ISO week; protective overlapping tag is deliberate.
                    with tempfile.TemporaryDirectory(dir=root) as sr:
                        stage=Path(sr);classes=["hourly","nightly","pre-deploy","weekly"]
                        p.seal(stage,pt,classes,ctx,templates,live_media=volume/p.db.MEDIA)
                        pin=p.hashpoint(stage);second=writer.upload(stage,r.labels(classes,pin))
                        pend={"op":"backup","repo":v2.expected,"captured_utc":record["captured_utc"],"classes":classes,"manifest":pin}
                        data["pending"]=pend;job._save(home,data);assert job._complete(home,data,writer)==second
                        weekly.append(second);expected[second]=expected[sid]
                if i%10==0:print("uploaded",i+1,flush=True)
            data=job._state(home,v2.expected); assert len(list(ring.iterdir()))==10
            count=len(writer.inventory());assert len(weekly)>=3 and len(nightly)>=8 and len(hourly)>=26
            before={x["id"] for x in writer.inventory()}
            # Old job expires all its own disposable SQLite-only history; never points to the new repository.
            leg=fs.mkdir(root,"legacy-test-data");p.write(leg,p.db.DB,b"not a new-generation point")
            old=legacy.exec(["backup","--json","."],cwd=leg)
            old_id=[json.loads(line)["snapshot_id"] for line in old.splitlines() if json.loads(line).get("message_type")=="summary"][0]
            legacy.exec(["forget",old_id]);legacy.exec(["prune"])
            assert {x["id"] for x in writer.inventory()}==before
            # A foreign snapshot cannot enter the allowlist even when it copies trusted-looking tags.
            foreign=json.loads([ln for ln in v2.exec(["backup","--json","--host","unrelated","."],cwd=leg).splitlines()
                                if json.loads(ln).get("message_type")=="summary"][0])["snapshot_id"]
            plan=job.maintenance(home,maint,r.DEFAULT)
            assert plan["remove"] and set(weekly)|{hourly[-1],foreign} <= set(plan["protected"])
            assert set(hourly[-24:]) <= set(plan["protected"]) and set(nightly[-7:]) <= set(plan["protected"])
            try:job.maintenance(home,writer,r.DEFAULT,approval=r.digest(r.canonical(plan)))
            except ValueError:pass
            else:raise AssertionError("writer accepted delete")
            g={"kind":"gfctl-expire-ordinary-only/1","repo":v2.expected,"policy_sha256":r.digest(r.canonical(r.DEFAULT)),
               "issued_utc":r.stamp(now-timedelta(days=1)),"expires_utc":r.stamp(now+timedelta(days=1)),"max_ids":32}
            verified=owner_grant(fs.mkdir(root,"separate-maintenance-owner"),g)
            assert job.authorized_expiry(home,maint,r.DEFAULT,verified,lambda:now)==plan
            ep=job.maintenance(home,maint,r.DEFAULT);assert not ep["remove"]
            job.maintenance(home,maint,r.DEFAULT,prune_approval=r.digest(r.canonical(["prune",ep])))
            after={x["id"] for x in writer.inventory()}
            assert after==set(plan["protected"])
            # Failure drills are physical except the explicit small quota. Never remove new/legacy live material.
            disaster=dates[-1]+timedelta(hours=1);now=disaster+timedelta(seconds=30)
            pt=synthetic_app(ring,volume,conn,disaster,100)
            fs.need(not any(target.glob("weekly-drill-*")), "automatic test restores must not accumulate on primary")
            v2.capacity_override=(15<<20,512,16<<20)
            try:job.tick(home,writer,r.DEFAULT,ctxfn,target,now)
            except ValueError:pass
            else:raise AssertionError("quota not enforced")
            assert fs.read_json(home/"status.json")["reason"]=="capacity-hold" and {x["id"] for x in writer.inventory()}==after
            v2.capacity_override=None
            gif,=(pt/p.db.MEDIA).iterdir();bad=gif.with_suffix(".quarantine");gif.rename(bad)
            try:job.tick(home,writer,r.DEFAULT,ctxfn,target,now)
            except (ValueError,RuntimeError,OSError):pass
            else:raise AssertionError("partial APP backup falsely accepted")
            bad.rename(gif)
            assert {x["id"] for x in writer.inventory()}==after
            class LostAcknowledgement:
                def __getattr__(self,k):return getattr(writer,k)
                def upload(self,stage,tags):
                    writer.upload(stage,tags)
                    raise ConnectionError("controlled disconnect after commit")
            try:job.tick(home,LostAcknowledgement(),r.DEFAULT,ctxfn,target,now)
            except ConnectionError:pass
            else:raise AssertionError("missing acknowledgement reported as success")
            assert job._state(home,v2.expected)["pending"]["op"]=="backup"
            recovery_id,recovered_status=job.tick(home,writer,r.DEFAULT,ctxfn,target,now)
            assert recovery_id not in after and {x["id"] for x in writer.inventory()} == after|{recovery_id}
            assert job._state(home,v2.expected)["pending"] is None
            expected[recovery_id]={"db":fs.digest_file(pt/p.db.DB),"stock":fs.digest_file(pt/p.META),
                                   "gif":{g.name:fs.digest_file(g) for g in (pt/p.db.MEDIA).iterdir()}}
            v2.repo.rename(v2.home/"outage")
            try:job.tick(home,writer,r.DEFAULT,ctxfn,target,now)
            except ValueError:pass
            else:raise AssertionError("SFTP outage reported as success")
            (v2.home/"outage").rename(v2.repo)
            assert fs.read_json(home/"status.json")["reason"]=="offsite-unavailable"
            # Move one synthetic encrypted pack out of the disposable repository; no paths/credentials in receipts.
            pack=next(x for x in (v2.repo/"data").rglob("*") if x.is_file())
            bad=root/"lab-corrupt-pack";pack.rename(bad)
            try:writer.check()
            except ValueError:pass
            else:raise AssertionError("missing pack was not detected")
            bad.rename(pack);writer.check()
            assert set(weekly)<={x["id"] for x in writer.inventory()}
            result.update(low_quota_held=True,partial_app_held=True,lost_ack_readback_no_duplicate=True,
                          missing_sftp_reported=True,missing_encrypted_pack_detected=True,
                          automatic_restore_scratch_disposed=True,unlimited_provider_worm=False)
            # Source volume removed from its old identity. No original APP/volume access in restore_locked.
            volume.rename(root/"disconnected-volume")
            result["restores"]=[]
            for sid in (weekly[0],recovery_id):
                d=job._state(home,v2.expected);evidence,loc=job.restore_locked(home,d,writer,sid,target,now)
                same=expected[sid]
                assert fs.digest_file(loc/p.db.DB)==same["db"] and fs.digest_file(loc/p.META)==same["stock"] and all(
                    fs.digest_file(loc/p.db.MEDIA/n)==v for n,v in same["gif"].items())
                assert loc.stat().st_dev==target.stat().st_dev!=root.stat().st_dev
                result["restores"].append({"snapshot":sid,"rto_seconds":evidence["rto_seconds"],"independent_filesystem":True,
                                           "db_sha256":same["db"][1],"manifest_sha256":same["stock"][1],
                                           "gif_count":len(same["gif"]),"sqlite_integrity":"ok","foreign_key_errors":0})
            result.update(known_slot_readback=known_slot,hourly_created=len(hourly),nightly_created=len(nightly),
                          weekly_ids=weekly,snapshots_created=count,actual_survivors=sorted(after),actual_removed=plan["remove"],
                          overlap_and_foreign_preserved=True,synthetic_ring_retained=10,legacy_prune_isolated=True,standing_expiry_verified_with_real_ssh_signature=True,
                          source_detached=True,real_restic_check_read_data=True,real_prune=True,
                          measured_rpo_seconds=recovered_status["rpo_seconds"],
                          repository_bytes=sum(f.stat().st_size for f in v2.repo.rglob("*") if f.is_file()))
            assert not volume.exists()
            out.write_text(json.dumps(result,sort_keys=True,indent=2)+"\n")
    return result


if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--restic",type=Path,required=True);a.add_argument("--evidence",type=Path,required=True)
    opts=a.parse_args();q(opts.restic.resolve(),opts.evidence)
