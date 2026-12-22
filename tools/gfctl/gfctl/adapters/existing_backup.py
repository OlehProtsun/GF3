"""Data plane for already committed GF3 v1 automatic backup bundles on one admitted host.

An installed host broker must supply and continue to validate BoundBackupSpace.
This module is not a CLI path resolver, live capture writer, service supervisor,
Restic credential manager, or production admission/consent authority.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat

from gfctl.adapters.app_backup_metadata import DIRECTORY, MAX_DIRS, MAX_MANIFEST, MAX_MEDIA, NAME
from gfctl.core import backup
from gfctl.core.backup_fs import (BackupError, mkdir, need, new_file, no_links, pairs,
                                 private, publish, read_json, regular, staging, sync_dir, write_json)


MAX_DB = 2 << 30
MAX_TOTAL = 3 << 30
OP = re.compile(r"[a-f0-9]{32}")
HOST = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?Z")
HASH = backup.HASH
WIRE = "gfctl-v1-auto-backup-plan/1"
SOURCE = "v1-automatic-referenced"


def _token(rx, v):
    return type(v) is str and rx.fullmatch(v) is not None


def _canon(v):
    return (json.dumps(v,allow_nan=False,sort_keys=True,ensure_ascii=True,separators=(",",":"))+"\n").encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _identity(p):
    t = p.lstat()
    return (t.st_dev,t.st_ino)


def _stamp(t):
    return (t.st_dev,t.st_ino,t.st_size,t.st_mtime_ns,t.st_ctime_ns,t.st_mode,t.st_uid,t.st_nlink)


@dataclass(frozen=True)
class BoundBackupSpace:
    """Fixed paths from a trusted same-host enrollment, not operator request fields.

    A real admission must also assure the vault is not a bind/alias inside the live
    volume and verify the backup read role. The synthetic realm is not authority.
    """
    realm: str
    host_id: str
    machine_sha256: str
    volume: Path
    volume_inode: tuple[int, int]
    volume_owner: int
    restore_vault: Path
    restore_vault_inode: tuple[int, int]

    def public_identity(self):
        return {"realm":self.realm,"host_id":self.host_id,"machine_sha256":self.machine_sha256,
                "volume_identity":list(self.volume_inode),"vault_identity":list(self.restore_vault_inode)}


def _entry(row,name,max_size,minimum=1):
    need(type(row) is dict and set(row)=={"name","size","sha256"} and row["name"]==name
         and type(row["size"]) is int and minimum<=row["size"]<=max_size and _token(HASH,row["sha256"]),
         "invalid v1 backup member")
    return (row["size"],row["sha256"])


def _trust(path, dev, owner, *, directory=False):
    st=no_links(path).lstat() if directory else regular(path)
    need((not directory or stat.S_ISDIR(st.st_mode)) and st.st_dev==dev
         and (os.name!="posix" or st.st_uid==owner and not st.st_mode&0o022),
         "foreign v1 backup entry owner, mount or mode")
    return st


def _exact_names(path, names):
    remaining=set(names)
    with os.scandir(path) as f:
        for x in f:
            need(x.name in remaining,"unexpected committed bundle entry")
            remaining.remove(x.name)
    need(not remaining,"missing committed bundle entry")


def _separate(a,b):
    # Also refuse obvious bind aliases of the volume or any backup-vault ancestor.
    need(a!=b and not a.is_relative_to(b) and not b.is_relative_to(a),"restore vault overlaps live volume")
    ai,bi=_identity(a),_identity(b)
    need(ai not in {_identity(p) for p in (b,*b.parents)}
         and bi not in {_identity(p) for p in (a,*a.parents)},"restore vault aliases the live volume")


@contextmanager
def _opened(path,dev,owner,limit):
    st=_trust(path,dev,owner)
    need(0<st.st_size<=limit,"v1 file exceeds bound")
    flags=os.O_RDONLY
    for name in ("O_NOFOLLOW","O_NONBLOCK","O_CLOEXEC","O_BINARY"):
        flags|=getattr(os,name,0)
    with os.fdopen(os.open(path,flags),"rb") as f:
        need(_stamp(os.fstat(f.fileno()))==_stamp(st),"v1 file changed during open")
        yield f,st
        need(_stamp(os.fstat(f.fileno()))==_stamp(st) and _stamp(path.lstat())==_stamp(st),
             "v1 file changed while opened")


def _digest_member(path,dev,owner,expected,sink=None):
    size,digest=expected
    h=hashlib.sha256()
    with _opened(path,dev,owner,size) as (f,s):
        need(s.st_size==size,"v1 backup member size changed")
        left=size
        while left:
            buf=f.read(min(1<<20,left))
            need(bool(buf),"truncated v1 backup member")
            left-=len(buf)
            h.update(buf)
            if sink is not None:
                sink.write(buf)
        need(f.read(1)==b"" and h.hexdigest()==digest,"v1 backup bytes changed or failed checksum")
    return expected


def _copy_member(src,dst,dev,owner,expected):
    with new_file(dst) as sink:
        value=_digest_member(src,dev,owner,expected,sink)
        sink.flush()
        os.fsync(sink.fileno())
    return value


def _metadata(root,dev,owner,now):
    stamp=_trust(root,dev,owner,directory=True)
    p=root/backup.LEGACY
    with _opened(p,dev,owner,MAX_MANIFEST) as (f,st):
        raw=f.read(MAX_MANIFEST+1)
        need(len(raw)==st.st_size,"v1 manifest changed while reading")
    d=json.loads(raw,object_pairs_hook=pairs)
    need(type(d) is dict and set(d)=={"version","database","mode","media","createdAtUtc"}
         and type(d["version"]) is int and d["version"]==1 and d["mode"]=="referenced"
         and _token(STAMP,d["createdAtUtc"]) and type(d["media"]) is list and len(d["media"])<=MAX_MEDIA,
         "unsupported automatic v1 backup")
    t=datetime.fromisoformat(d["createdAtUtc"][:-1]+"+00:00")
    need(t<=now,"v1 backup timestamp is in the future")
    m={backup.DB:_entry(d["database"],backup.DB,MAX_DB,100)}
    names=[]
    for row in d["media"]:
        name=row.get("name") if type(row) is dict else None
        need(_token(backup.GIF,name) and name not in names,"invalid v1 backup media name")
        names.append(name)
        m[backup.MEDIA+"/"+name]=_entry(row,name,backup.MAX_MEDIA)
    need(names==sorted(names) and sum(x[0] for x in m.values())+len(raw)<=MAX_TOTAL,"unstable or oversized v1 bundle")
    folder=root/backup.MEDIA
    fstat=_trust(folder,dev,owner,directory=True)
    _exact_names(root,{backup.DB,backup.MEDIA,backup.LEGACY})
    _exact_names(folder,names)
    for name,e in m.items():
        need(_trust(root/name,dev,owner).st_size==e[0],"v1 member size differs")
    m[backup.LEGACY]=(len(raw),_sha(raw))
    need(_stamp(root.lstat())==_stamp(stamp) and _stamp(folder.lstat())==_stamp(fstat),
         "v1 bundle changed while reading metadata")
    return d["createdAtUtc"],m


def _inspect_sealed(path,dev,owner):
    with _opened(path,dev,owner,MAX_DB) as (opened,_):
        if os.name=="posix" and Path("/proc/self/fd").is_dir():
            # Prefer the verified open descriptor's address and revalidate the
            # named file and full committed inventory after SQLite closes.
            uri="file:/proc/self/fd/%d?mode=ro&immutable=1"%opened.fileno()
        else:
            uri=path.as_uri()+"?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri,uri=True,timeout=1)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            history,refs=backup._inspect(db)
        return history,refs


def _inspect(root,dev,owner,manifest_sha,now):
    stamps=_stamps(root,dev,owner)
    created,m=_metadata(root,dev,owner,now)
    need(m[backup.LEGACY][1]==manifest_sha,"selected v1 manifest changed")
    for n,value in m.items():
        _digest_member(root/n,dev,owner,value)
    hist,refs=_inspect_sealed(root/backup.DB,dev,owner)
    matched={n.split("/",1)[1]:entry[0] for n,entry in m.items() if n.startswith(backup.MEDIA+"/")}
    need(matched==refs,"v1 backup is missing or has mismatched referenced communication media")
    # Refuse a late WAL/SHM, renamed folder, or retention race. Other shelf
    # children may be created/rotated independently by the old producer.
    need(_stamps(root,dev,owner)==stamps and _metadata(root,dev,owner,now)==(created,m),
         "v1 backup changed before completing review")
    return {"created_at":created,"media_count":len(matched),"db_bytes":m[backup.DB][0],
            "payload_bytes":sum(x[0] for x in m.values()),"ef_count":len(hist),"ef_history_sha256":_sha(_canon(hist)),
            "manifest_sha256":manifest_sha,"members":[[n,*m[n]] for n in sorted(m)]}


def _stamps(root,dev,owner):
    s={".":_stamp(_trust(root,dev,owner,directory=True)),backup.MEDIA:_stamp(_trust(root/backup.MEDIA,dev,owner,directory=True))}
    expected={backup.LEGACY,backup.DB,backup.MEDIA}
    _exact_names(root,expected)
    for n in (backup.LEGACY,backup.DB):
        s[n]=_stamp(_trust(root/n,dev,owner))
    with os.scandir(root/backup.MEDIA) as rows:
        for r in rows:
            need(len(s)<MAX_MEDIA+4 and _token(backup.GIF,r.name),"unrecognized v1 media inventory")
            n=backup.MEDIA+"/"+r.name
            s[n]=_stamp(_trust(root/n,dev,owner))
    return s


def _owned_dir(root,name):
    f=root/name
    try:
        return mkdir(root,name)
    except FileExistsError:
        return private(f,True)


@contextmanager
def _receipt_lock(root):
    # Local receipt transaction mutex only. Does not touch or replace the live
    # host's v1 deployment, offsite timer or v1 backup coordinator lock.
    p=root/"backup-receipt.lock"
    try:
        with new_file(p) as f:
            f.write(b"v1\n")
            f.flush()
            os.fsync(f.fileno())
        sync_dir(root)
    except FileExistsError:
        pass
    st=private(p).lstat()
    with os.fdopen(os.open(p,os.O_RDWR|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_BINARY",0)),"r+b") as f:
        need(os.path.samestat(st,os.fstat(f.fileno())),"receipt mutex changed while opening")
        if os.name=="posix":
            import fcntl
            try:
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise BackupError("backup receipt transaction busy") from exc
        else:
            import msvcrt
            try:
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise BackupError("backup receipt transaction busy") from exc
        yield  # Descriptor close releases the kernel lock even after process death.


def _plan_digest(plan):
    return _sha(_canon(plan))


class ExistingBackup:
    """Use a bounded existing v1 backup. No app, live DB, credentials or offsite operations."""

    def __init__(self, enroll):
        need(callable(enroll),"trusted local backup enrollment callback required")
        self._enroll=enroll
        self._space=enroll()
        self._bound()

    def _bound(self):
        s=self._space
        need(type(s) is BoundBackupSpace and self._enroll()==s
             and s.realm in ("installed-single-host","synthetic-lab")
             and _token(HOST,s.host_id) and _token(HASH,s.machine_sha256)
             and type(s.volume_owner) is int and 0<=s.volume_owner<(1<<32)
             and type(s.volume_inode) is tuple and len(s.volume_inode)==2
             and type(s.restore_vault_inode) is tuple and len(s.restore_vault_inode)==2
             and all(type(n) is int and n>=0 for n in (*s.volume_inode,*s.restore_vault_inode)),
             "same-host backup enrollment changed")
        need(s.realm!="installed-single-host" or os.name=="posix","installed same-host backup requires POSIX admission")
        p=no_links(s.volume)
        r=private(s.restore_vault,True)
        need(p.is_dir() and _identity(p)==s.volume_inode and _identity(r)==s.restore_vault_inode,
             "wrong enrolled volume or backup vault")
        _trust(p,s.volume_inode[0],s.volume_owner,directory=True)
        _separate(p,r)
        return s

    def _root(self,snapshot_id):
        need(_token(NAME,snapshot_id),"select a committed automatic v1 backup ID")
        s=self._bound()
        shelf=s.volume/DIRECTORY
        _trust(shelf,s.volume_inode[0],s.volume_owner,directory=True)
        return shelf/snapshot_id

    @staticmethod
    def offsite_status():
        # No repository lookup, credential loading, provider enrollment or writes.
        return {"availability":"unavailable","coverage":"not-verified","existing_v1_offsite_untouched":True,
                "write_authorized":False,"retention_authorized":False}

    def candidates(self):
        """Read bounded metadata only; a candidate is not a verified recovery point."""
        s=self._bound()
        shelf=s.volume/DIRECTORY
        try:
            _trust(shelf,s.volume_inode[0],s.volume_owner,directory=True)
        except FileNotFoundError:
            self._bound()
            return {"source":SOURCE,"state":"empty","snapshots":[],"offsite":self.offsite_status()}
        now=datetime.now(timezone.utc)
        rows=[]
        partial=False
        with os.scandir(shelf) as files:
            for i,f in enumerate(files):
                if i>=MAX_DIRS:
                    partial=True
                    break
                if _token(NAME,f.name):
                    try:
                        created,m=_metadata(shelf/f.name,s.volume_inode[0],s.volume_owner,now)
                        rows.append({"snapshot_id":f.name,"created_at":created,"manifest_sha256":m[backup.LEGACY][1],
                                     "media_count":len(m)-2,"verified":False})
                    except (BackupError,OSError,ValueError,TypeError,KeyError,RecursionError):
                        partial=True
                elif not f.name.startswith("."):
                    partial=True
        self._bound()
        return {"source":SOURCE,"state":"partial" if partial else "present" if rows else "empty",
                "snapshots":sorted(rows,key=lambda x:(x["created_at"],x["snapshot_id"]),reverse=True),
                "offsite":self.offsite_status()}

    def review(self,snapshot_id,manifest_sha256,*,operation_id=None):
        need(_token(HASH,manifest_sha256) and (operation_id is None or _token(OP,operation_id)),
             "trusted v1 manifest SHA-256 and exact operation ID required")
        s=self._bound()
        d=_inspect(self._root(snapshot_id),s.volume_inode[0],s.volume_owner,manifest_sha256,datetime.now(timezone.utc))
        self._bound()
        p={"format":WIRE,"scope":SOURCE,"snapshot_id":snapshot_id,"target":"fresh-private-same-host-volume",
           "operation_id":operation_id,"binding":s.public_identity(),"data":d,"app_activation":False,"live_replace":False}
        return {"plan":p,"review_sha256":_plan_digest(p)}

    def _operation(self,operation_id,approval):
        need(_token(OP,operation_id) and _token(HASH,approval),"exact operation ID and reviewed SHA required")
        s=self._bound()
        return s,s.restore_vault/"backup-copy-claims"/(operation_id+".json"),s.restore_vault/("restore-"+operation_id)

    def reconcile(self,operation_id,approval):
        s,p,target=self._operation(operation_id,approval)
        if not os.path.lexists(p):
            need(not os.path.lexists(target),"unowned restore destination")
            return {"state":"not-claimed","operation_id":operation_id}
        c=read_json(private(p),limit=MAX_MANIFEST+16384)
        need(type(c) is dict and set(c)=={"operation_id","plan","review_sha256"}
             and c["operation_id"]==operation_id and c["review_sha256"]==approval and _plan_digest(c["plan"])==approval
             and c["plan"]["format"]==WIRE and c["plan"]["operation_id"]==operation_id
             and c["plan"]["binding"]==s.public_identity(),
             "restore operation or volume identity conflict")
        if not os.path.lexists(target):
            return {"state":"pending","operation_id":operation_id}
        private(target,True)
        _exact_names(target,{"volume","receipt.json"})
        actual=read_json(private(target/"receipt.json"),limit=MAX_MANIFEST+16384)
        expected=self._result(c,target.name)
        need(actual==expected,"materialization receipt changed")
        f=private(target/"volume",True)
        owner=f.stat().st_uid
        material=_inspect(f,s.restore_vault_inode[0],owner,c["plan"]["data"]["manifest_sha256"],datetime.now(timezone.utc))
        need(material==c["plan"]["data"],"materialized v1 snapshot differs")
        self._bound()
        return actual

    @staticmethod
    def _result(c,dest):
        p=c["plan"]
        return {"format":"gfctl-v1-auto-backup-receipt/1","state":"materialized-local-data",
                "scope":SOURCE,"operation_id":c["operation_id"],"review_sha256":c["review_sha256"],
                "binding":p["binding"],"snapshot_id":p["snapshot_id"],"data":p["data"],
                "private_volume":dest+"/volume","application_started":False,"actual_rollback":False,
                "local_data_verified":True,"offsite_restore_verified":False,"release_compatibility_verified":False}

    def materialize(self,snapshot_id,manifest_sha256,*,operation_id,review_sha256):
        """Prepare new isolated files; never bind, replace, enqueue, or start a workload.

        The broker is responsible for a live independently authorized exact review.
        Kernel-serialized local receipts safely reconcile after interrupted transport.
        """
        need(_token(NAME,snapshot_id) and _token(HASH,manifest_sha256),"exact committed automatic backup required")
        s,p,target=self._operation(operation_id,review_sha256)
        with _receipt_lock(s.restore_vault):
            previous=self.reconcile(operation_id,review_sha256)
            if previous["state"]=="materialized-local-data":
                need(previous["snapshot_id"]==snapshot_id and previous["data"]["manifest_sha256"]==manifest_sha256,
                     "completed operation selected a different backup")
                return previous
            r=self.review(snapshot_id,manifest_sha256,operation_id=operation_id)
            need(r["review_sha256"]==review_sha256,"v1 backup review changed")
            claim={"operation_id":operation_id,**r}
            _owned_dir(s.restore_vault,p.parent.name)
            if previous["state"]=="pending":
                need(read_json(private(p),limit=MAX_MANIFEST+16384)==claim,"pending copy has a different approved review")
            else:
                write_json(p,claim)
                sync_dir(p.parent)
            usage=shutil.disk_usage(s.restore_vault)
            d=r["plan"]["data"]
            reserve=max(64<<20, usage.total//20)
            need(usage.free>=d["payload_bytes"]+reserve,"insufficient private restore space after reserve")
            if hasattr(os,"statvfs"):
                st=os.statvfs(s.restore_vault)
                need(st.f_favail>=len(d["members"])+16,"insufficient private restore inodes")
            origin=self._root(snapshot_id)
            before=_stamps(origin,s.volume_inode[0],s.volume_owner)
            with staging(s.restore_vault) as stage:
                volume=mkdir(stage,"volume")
                media=mkdir(volume,backup.MEDIA)
                for name,size,digest in r["plan"]["data"]["members"]:
                    _copy_member(origin/name,volume/name,s.volume_inode[0],s.volume_owner,(size,digest))
                copied=_inspect(volume,s.restore_vault_inode[0],volume.stat().st_uid,manifest_sha256,datetime.now(timezone.utc))
                need(copied==r["plan"]["data"] and _stamps(origin,s.volume_inode[0],s.volume_owner)==before,
                     "v1 source or private clone changed during materialization")
                result=self._result(claim,target.name)
                write_json(stage/"receipt.json",result)
                for directory in (media,volume,stage):
                    sync_dir(directory)
                self._bound()
                publish(stage,target)
            return self.reconcile(operation_id,review_sha256)
