#!/usr/bin/env python3
"""Fixed private guest staging and a fresh synthetic business-row readback. Disposable KVM only."""
import base64
import contextlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent))
import qualification as q

RECORDS={"topology.json":("lab-authority",4096),"topology.json.sig":("lab-authority",128),
         "enrollment.json":("stock-records",4096),"enrollment.json.sig":("stock-records",2048),
         "approval.json":("lab-authority",4096),"approval.json.sig":("lab-authority",128),
         "observation.json":("stock-records",4096),"observation.json.sig":("stock-records",2048),
         "operation.json":("stock-records",4096),"operation.json.sig":("stock-records",2048)}


def host(req):
    p=Path("/etc/gf3-qemu-attached");h=q.query("/usr/bin/hostname")
    vm=Path("/sys/devices/virtual/dmi/id/product_uuid").read_text().strip().lower()
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    q.need(q.shape(req,"vm_uuid hostname boot_id inventory_sha256") and req=={"vm_uuid":vm,"hostname":h,"boot_id":boot,
        "inventory_sha256":q.sha(q.read(q.MEDIA/"inventory.json",16384))} and q.match(q.UUID,vm) and q.match(q.UUID,boot)
        and re.fullmatch(r"gf3ev-adoption-[a-f0-9]{8}",h) is not None and q.read(p,128).decode("ascii").strip()==vm
        and all(not os.path.lexists(p) for p in q.FORBIDDEN),"foreign-private-guest-identity")
    q.need(os.geteuid()==0 and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode and
        Path(__file__)==q.MEDIA/"qualification/hosted_guest.py" and q.query("/usr/bin/systemd-detect-virt","--vm")=="kvm"
        and all(not q.query("/usr/sbin/ip",fam,"route","show","table","all","default") for fam in ("-4","-6")) and
        re.search(rb" - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ",Path("/proc/self/mountinfo").read_bytes()) is None,
        "foreign-private-guest-platform")
    for media in (q.MEDIA,q.FIRST):
        x=q.query("/usr/bin/findmnt","-n","-T",str(media),"-o","TARGET,FSTYPE,OPTIONS").split()
        q.need(len(x)==3 and x[:2]==[str(media),"iso9660"] and "ro" in x[2].split(","),"unapproved-lab-media")
    return h[-8:]


def write(path,raw):
    # Only paths selected below, in newly created root-owned disposable test directories.
    if os.path.lexists(path):q.read(path,4096)
    t=path.parent/("."+path.name+".stage")
    with t.open("xb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
    t.chmod(0o600);os.replace(t,path)


def staging(a):
    q.need(not any(os.path.lexists(p) for p in (q.ROOT,q.MARKER.parent,q.SLOT)),"guest-stage-is-one-shot")
    m=q.MEDIA/"qualification"
    payload=q.read(m/"inputs/gfctl-live-r4.pyz",20<<20);q.need(len(payload)==q.BUNDLE_BYTES and q.sha(payload)==q.BUNDLE,"wrong-disposable-stock-payload")
    q.MARKER.parent.mkdir(mode=0o700);q.ROOT.mkdir(mode=0o700)
    for n in ("inbox","lab-authority","stock-records","stock-trust"):(q.ROOT/n).mkdir(mode=0o700)
    write(q.ROOT/"inbox/gfctl-live-r4.pyz",payload)
    write(q.ROOT/"inbox/gfctl-live-r4.pyz.sig",q.read(m/"inputs/gfctl-live-r4.pyz.sig",2048))
    for role in ("release","site","observation","operation"):write(q.TRUST/role,q.read(m/"inputs"/role,512))
    write(q.MARKER,q.canon({"kind":"gfctl-v1-qualification-disposable-marker/1","scope":q.SCOPE,
           "vm_uuid":a["vm_uuid"],"hostname":a["hostname"]}))
    observed=q.guest()
    return {"result":"LAB_KEYS_STAGED","identity":observed,"production_authorized":False}


def records(files):
    q.guest()
    q.need(type(files) is dict and 0<len(files)<=len(RECORDS) and files.keys()<=RECORDS.keys(),"unrecognized-lab-file")
    output={}
    for name,val in files.items():
        folder,n=RECORDS[name];raw=base64.b64decode(val,validate=True)
        q.need(0<len(raw)<=n,"unbounded-lab-record")
        out="approval.json"+name.removeprefix("operation.json") if name.startswith("operation.json") else name
        output[q.ROOT/folder/out]=raw
    for p,r in output.items():write(p,r)
    return {"result":"LAB_RECORDS_STAGED","count":len(output),"production_authorized":False}


def row(nonce):
    q.guest()
    root=Path("/var/lib/docker/volumes")/("gf3-analogue-"+nonce)/"_data"
    p=root/"SQLite.db";a=p.lstat()
    q.need(p.resolve()==p and a.st_nlink==1 and p.is_file() and a.st_size>0,"wrong-synthetic-active-db")
    # A quiescent clone or immutable=1 would miss committed live WAL content; this fixed read-only reader is LAB only.
    with contextlib.closing(sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=2)) as sql:
        sql.execute("pragma query_only=ON");sql.execute("begin")
        got=sql.execute("select id,title,body,gif_attachment_json from communication_message where gif_attachment_json is not null limit 2").fetchall()
        q.need(len(got)==1 and type(got[0][0]) is int and got[0][1]=="Synthetic private fixture","fixture-active-business-marker-missing")
        ef=[r[0] for r in sql.execute('select MigrationId from __EFMigrationsHistory order by MigrationId collate binary')]
        q.need(len(ef)==90 and ef[-1]=="20261219160000_AddEmployeeHeroThemes","unexpected-active-ef-baseline")
    b=p.lstat();q.need((a.st_dev,a.st_ino)==(b.st_dev,b.st_ino),"active-db-replaced-during-readback")
    return {"result":"LAB_ACTIVE_ROW_READBACK","source":"fresh-live-sqlite-query-only","db_device":a.st_dev,"db_inode":a.st_ino,
            "marker_sha256":q.sha(q.canon(got[0])),"ef_sha256":q.sha(q.canon(ef))}


def backup_basis(nonce):
    """Read-only incumbent fingerprint. It neither creates nor tests a managed backup."""
    import managed_backup_witness as verify
    q.guest()
    live=Path("/var/lib/docker/volumes")/("gf3-analogue-"+nonce)/"_data"
    before=verify.basis(live);content=before["content"]
    q.need(0<len(content["refs"])<=len(content["media"]) and len(content["ef"])==90,
           "expected-existing-v1-native-fixture-not-proven")
    return {"kind":"LAB_NATIVE_EXISTING_V1_DATA_BASIS/1","scope":"isolated-existing-v1-read-only",
            "logical_sqlite_sha256":content["logical_db_sha256"],"ef_ids_sha256":verify.digest([r[0] for r in content["ef"]]),
            "media_set_sha256":verify.digest(content["media"]),"ef_count":len(content["ef"]),"media_count":len(content["media"]),
            "referenced_media_count":len(content["refs"]),"basis_sha256":verify.digest(before),"db_inode":before["db_inode"],
            "integrity_ok":True,"foreign_key_errors":0,"created_backup":False,"verified_restore":False,"production_authorized":False}


def main():
    raw=sys.stdin.buffer.read(65537);q.need(0<len(raw)<=65536,"oversized-guest-stage-request")
    req=q.record(raw);q.need(q.shape(req,"action identity records"),"invalid-guest-stage-request")
    nonce=host(req["identity"])
    if req["action"]=="stage" and req["records"] is None:return staging(req["identity"])
    if req["action"]=="records":return records(req["records"])
    if req["action"]=="row" and req["records"] is None:return row(nonce)
    if req["action"]=="backup-basis" and req["records"] is None:return backup_basis(nonce)
    raise ValueError("unsupported-disposable-guest-stage")


if __name__=="__main__":
    try:print(q.canon(main()).decode("ascii"))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,sqlite3.Error):
        print('{"production_authorized":false,"result":"LAB_GUEST_STAGE_BLOCKED"}')
        raise SystemExit(3)
