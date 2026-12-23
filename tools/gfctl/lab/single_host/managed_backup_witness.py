"""Read-only, independent existing-v1 LAB backup witness. No CLI, SSH target or write method.
The caller supplies the *already observed* operator review, terminal ledger row and pre-backup
source snapshot from the same attested guest. A manifest created by the writer cannot attest to
itself. Local copies do not certify external storage, scheduling, recovery or a deployed owner.
"""
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from datetime import datetime,timezone
from pathlib import Path
from uuid import UUID

MEDIA="communication-gifs";DB="SQLite.db";MANIFEST="backup-manifest.json"
MAX_DB=128<<20;MAX_GIF=32<<20;MAX_POINT=512<<20;MAX_FILES=4096
MAX_STATEMENTS=250000


def need(v,why):
    if not v:raise ValueError(why)
def exact(s,n):return type(s) is str and re.fullmatch(r"[a-f0-9]{"+str(n)+r"}",s) is not None
def digest(d):
    return hashlib.sha256(json.dumps(d,sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")).hexdigest()
def keys(d,fields):return type(d) is dict and set(d)==set(fields.split())
def node(st):return [st.st_dev,st.st_ino]
def unique(x):
    d=dict(x);need(len(d)==len(x),"duplicate-manifest-field");return d


def directory(p,*,private=False):
    st=p.lstat()
    need(p.is_absolute() and p==p.resolve(strict=True) and stat.S_ISDIR(st.st_mode),"unbound-directory")
    if private:need(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700 and
                    not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(p)),"nonprivate-point-directory")
    return st


def fileinfo(p,limit,*,private=False,body=False):
    need(p==p.resolve(strict=True),"unbound-file")
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=limit and os.path.samestat(st,p.lstat()),"unbound-or-oversize-file")
        if private:need(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600 and
                        not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(f.fileno())),"nonprivate-point-file")
        offset=0;h=hashlib.sha256();out=bytearray()
        while block:=f.read(64<<10):
            offset+=len(block);need(offset<=limit,"file-exceeds-limit");h.update(block)
            if body:out.extend(block)
        en=os.fstat(f.fileno())
        need(en.st_size==st.st_size==offset and en.st_ctime_ns==st.st_ctime_ns and os.path.samestat(st,p.lstat()),"file-identity-drift")
        return {"size":offset,"sha256":h.hexdigest()},bytes(out)


def media(directory_path,*,private):
    st=directory(directory_path,private=private)
    with os.scandir(directory_path) as scan:
        names=[]
        for entry in scan:
            need(len(names)<MAX_FILES and re.fullmatch(r"[a-f0-9]{32}\.gif",entry.name) and entry.is_file(follow_symlinks=False),"invalid-lab-media-inventory")
            names.append(entry.name)
    result={};total=0
    for name in sorted(names):
        info,_=fileinfo(directory_path/name,MAX_GIF,private=private)
        total+=info["size"];need(total<=MAX_POINT,"oversize-lab-media-set");result[name]=info
    en=directory_path.lstat();need(os.path.samestat(st,en) and st.st_ctime_ns==en.st_ctime_ns,"media-directory-drift")
    return result


def sqlite_basis(root,*,sealed):
    path=root/DB;st=path.lstat()
    need(path==path.resolve(strict=True) and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=MAX_DB,"invalid-lab-database")
    if sealed:need(all(not os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal")),"backup-not-standalone")
    uri=path.as_uri()+"?mode=ro"+("&immutable=1" if sealed else "")
    with contextlib.closing(sqlite3.connect(uri,uri=True,timeout=2)) as con:
        con.execute("PRAGMA query_only=ON");con.execute("PRAGMA trusted_schema=OFF")
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,32<<20)
        due=time.monotonic()+120;con.set_progress_handler(lambda:int(time.monotonic()>due),10000)
        con.execute("BEGIN")
        need(con.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and con.execute("PRAGMA foreign_key_check").fetchone() is None,"invalid-lab-sqlite-integrity")
        ef=list(map(list,con.execute("SELECT MigrationId,ProductVersion FROM __EFMigrationsHistory ORDER BY MigrationId COLLATE binary")))
        need(0<len(ef)<=4096 and len({r[0] for r in ef})==len(ef) and all(type(i) is str and re.fullmatch(r"[0-9]{14}_[A-Za-z][A-Za-z0-9_]*",i)
             and type(v) is str and 0<len(v)<=80 for i,v in ef),"invalid-lab-ef-history")
        # Digest *logical* SQLite including WAL-committed application rows, schema, sequence
        # and non-message tables. Copy bytes/layout and a simple row-count are not sufficient.
        dbhash=hashlib.sha256();total=0
        for seq,statement in enumerate(con.iterdump()):
            raw=statement.encode("utf-8");total+=len(raw)
            need(seq<MAX_STATEMENTS and total<=MAX_POINT and time.monotonic()<=due,"oversize-lab-logical-db")
            dbhash.update(len(raw).to_bytes(8,"big"));dbhash.update(raw)
        refs={}
        def add(entry):
            need(type(entry) is dict,"invalid-lab-gif-reference")
            obj=unique([(k.casefold(),v) for k,v in entry.items()]);key=UUID(obj["key"]);size=obj["size"]
            need(key.int!=0 and type(size) is int and 0<size<=MAX_GIF and refs.get(key.hex+".gif",size)==size,"invalid-lab-gif-reference")
            refs[key.hex+".gif"]=size
        available={r[1].casefold() for r in con.execute('PRAGMA table_info("communication_message")')}
        cols=[col for col in ("gif_attachment_json","photo_attachment_json","content_blocks_json") if col in available]
        need("gif_attachment_json" in cols,"unknown-lab-business-data-schema")
        for n,row in enumerate(con.execute("SELECT "+",".join(cols)+" FROM communication_message")):
            need(n<MAX_STATEMENTS,"too-many-lab-business-rows")
            for col,cell in zip(cols,row):
                if cell is None:continue
                need(type(cell) is str and len(cell)<=16384,"invalid-lab-gif-reference")
                obj=json.loads(cell,object_pairs_hook=unique)
                if col!="content_blocks_json":add(obj);continue
                need(type(obj) is list,"unknown-lab-content-blocks")
                for block in obj:
                    need(type(block) is dict,"unknown-lab-content-block")
                    rec=unique([(k.casefold(),v) for k,v in block.items()])
                    if rec.get("type") in ("gif","photo"):add(rec.get("media"))
    need(os.path.samestat(st,path.lstat()),"live-database-replaced")
    return {"logical_db_sha256":dbhash.hexdigest(),"ef":ef,"refs":refs},node(st)


def basis(root,*,sealed=False):
    vol=directory(root,private=sealed);s,db=sqlite_basis(root,sealed=sealed)
    all_media=media(root/MEDIA,private=sealed)
    need(all(name in all_media and all_media[name]["size"]==length for name,length in s["refs"].items()),"referenced-gif-not-preserved")
    need(os.path.samestat(vol,root.lstat()),"volume-replaced")
    return {"content":{**s,"media":all_media},"volume":{"mount_device":vol.st_dev,"mount_inode":vol.st_ino},"db_inode":db}


def witness(live,state_parent,*,before,review,ledger):
    """No connection, installation or action is performed by this witness.
    state_parent is the actual enrolled state.parent. The fixed shelf/request is derived
    from the *separate* review. A changed unquiesced LAB dataset is not a pass.
    """
    now=basis(live)
    need(now==before,"source-changed-from-qualified-backup-window")
    return point_witness(state_parent,before=before,review=review,ledger=ledger)


def point_witness(state_parent,*,before,review,ledger):
    """Reopen an archived point against its durable pre-capture evidence, not the current legitimate live database."""
    now=before
    need(keys(review,"plan identity approval") and keys(review["identity"],"release workload_sha256 app_container volume db_inode shelf_parent ef_ids_sha256"),
         "unknown-reviewed-backup-identity")
    p,identity,approval=review["plan"],review["identity"],review["approval"]
    need(keys(p,"kind owner action generation review boot ledger_sha256 ingress_sha256 request target issued expires") and p["kind"]=="gf3-same-host-control-v1-local-backup-plan"
         and p["owner"]=="v2" and p["action"]=="backup-local" and exact(p["request"],32) and p["target"]==digest(identity) and approval==digest(p)
         and all(exact(p[k],64) for k in ("review","ledger_sha256","ingress_sha256")) and str(UUID(p["boot"]))==p["boot"]
         and type(p["generation"]) is int and p["generation"]>0 and type(p["issued"]) is int and p["expires"]==p["issued"]+300,
         "unbound-local-backup-plan")
    rid=p["request"];header={**{k:p[k] for k in ("request","generation","boot","target","issued")},"approval":approval}
    need(type(ledger) is dict and ledger.get("status")=="backup-completed" and ledger.get("action")=="backup-local" and
         all(ledger.get(k)==v for k,v in header.items() if k!="request") and exact(ledger.get("result_sha256"),64) and
         ledger.get("ingress_sha256")==p["ingress_sha256"],
         "missing-separate-terminal-backup-readback")
    known=now["content"]
    need(exact(identity["release"],40) and exact(identity["workload_sha256"],64) and exact(identity["app_container"],64) and
         identity["volume"]==now["volume"] and identity["db_inode"]==now["db_inode"] and
         identity["shelf_parent"]==node(directory(state_parent)) and identity["ef_ids_sha256"]==digest([i for i,_v in known["ef"]]),"independent-source-inventory-mismatch")
    shelf=state_parent/"managed-local-backups";directory(shelf,private=True)
    point=shelf/("local-"+rid);s=directory(point,private=True)
    need(set(x.name for x in point.iterdir())=={DB,MEDIA,MANIFEST},"unexpected-local-backup-member")
    db_info,_=fileinfo(point/DB,MAX_DB,private=True);manifest_info,raw=fileinfo(point/MANIFEST,4<<20,private=True,body=True)
    need(manifest_info["sha256"]==ledger["result_sha256"] and
         ledger.get("backup_site")==node(directory(state_parent))+node(directory(shelf,private=True)),"terminal-result-does-not-bind-published-point")
    man=json.loads(raw,object_pairs_hook=unique)
    need(keys(man,"kind scope point created_utc identity files ef_history control") and man["kind"]=="gfctl-v2-same-host-local-data/1"
         and man["scope"]=="local-data-online-full" and man["point"]==point.name and man["identity"]==identity and man["control"]==header,
         "manifest-does-not-bind-approved-backup")
    stamp=datetime.fromisoformat(man["created_utc"])
    need(stamp.tzinfo is not None and stamp.utcoffset()==timezone.utc.utcoffset(stamp) and p["issued"]-1<=stamp.timestamp()<=time.time()+1,"unbound-backup-time")
    copy=basis(point,sealed=True)
    need(copy["content"]==known and copy["db_inode"]!=now["db_inode"],"local-point-content-differs-from-live-source")
    files=[{"name":DB,"mode":"0600",**db_info},*({"name":MEDIA+"/"+n,"mode":"0600",**info} for n,info in known["media"].items())]
    need(man["ef_history"]==known["ef"] and man["files"]==files and os.path.samestat(s,point.lstat()) and s.st_ctime_ns==point.lstat().st_ctime_ns,
         "snapshot-file-inventory-or-ef-history-mismatch")
    return {"kind":"LAB_INDEPENDENT_LOCAL_BACKUP_READBACK/1","request":rid,"source_release":identity["release"],
            "plan_sha256":approval,"manifest_sha256":manifest_info["sha256"],"logical_db_sha256":known["logical_db_sha256"],
            "media_set_sha256":digest(known["media"]),"media_count":len(known["media"]),"referenced_gifs":len(known["refs"]),
            "ef_count":len(known["ef"]),"sqlite_integrity_ok":True,"foreign_key_errors":0,
            "offsite_or_restore_qualified":False,"production_qualified":False}
