"""Bounded, read-only evidence for per-filesystem storage planning. Never approves a release or restore."""
import re,stat,time
from gfctl.core.lab import Blocked,read_private
from gfctl.core.storage_objects import need
from gfctl.core import backup
from gfctl.contracts import digest
from gfctl.core.backup_fs import private
def head_selection(idx):
    copies=idx.get("copies");need(type(copies) is dict and copies,"no enrolled backup catalog")
    if "latest_capture" not in idx:
        need(len(copies)<=256,"old unindexed catalog exceeds bounded latest lookup; an identified capture is required")
        return list(copies.items()),None
    head=idx["latest_capture"]
    need(type(head) is dict and set(head)=={"id","manifest_sha256","captured_at"} and type(head["id"]) is str and
      re.fullmatch("gf-[0-9a-f]{32}",head["id"]) and type(head["manifest_sha256"]) is str and re.fullmatch("[0-9a-f]{64}",head["manifest_sha256"])
      and type(head["captured_at"]) is str and copies.get(head["id"])==head["manifest_sha256"] and head["id"] in idx.get("sources",{}),
      "last-completed capture pointer disagrees with the immutable per-ID catalog")
    return [(head["id"],head["manifest_sha256"])],head["captured_at"]
def latest(root,*,budget=1.1):
    from gfctl.adapters.installed_backup import InstalledBackup
    from gfctl.monitor_signals import epoch
    until=time.monotonic()+budget;svc=InstalledBackup(root);idx=svc._index()
    selected,recorded_at=head_selection(idx);newest=None
    for key,pin in selected:
        need(time.monotonic()<until and type(key) is str and re.fullmatch("gf-[0-9a-f]{32}",key) and type(pin) is str and re.fullmatch("[0-9a-f]{64}",pin),"unknown backup index or measurement budget exceeded")
        bundle=svc.vault/key;doc=read_private(bundle/backup.MANIFEST,limit=64<<10)
        need(backup.manifest_digest(bundle)==pin and doc.get("backup_id")==key and doc.get("kind")=="BackupManifest","sealed backup manifest differs")
        src=idx["sources"].get(key);compat=doc.get("compatibility",{})
        need(type(src) is dict and src.get("host_id")==idx["host_id"] and src.get("instance")==idx["instance"] and src.get("release")==compat.get("release") and src.get("image_digest")==compat.get("image_digest"),"backup belongs to another enrolled volume or release")
        need(recorded_at is None or recorded_at==doc.get("captured_at"),"last capture pointer differs from the sealed manifest time")
        stamp=epoch(doc.get("captured_at"));need(stamp is not None and 0<stamp<=time.time()+1,"unknown or future backup time")
        if newest is None or stamp>newest[0]:newest=(stamp,key,pin,bundle,doc)
    _,key,pin,bundle,doc=newest;entries=doc.get("files");names=set();rounded=0;total=0;members=[]
    need(type(entries) is list and 1<=len(entries)<=256,"backup member inspection budget exceeded")
    for e in entries:
        need(time.monotonic()<until and type(e) is dict and type(e.get("name")) is str and type(e.get("size")) is int and e["size"]>=0 and e.get("mode")=="0600" and type(e.get("sha256")) is str and re.fullmatch("[a-f0-9]{64}",e["sha256"]),"unknown manifest member")
        name=e["name"];need(name not in names and (name==backup.DB or re.fullmatch("communication-gifs/[0-9a-f]{32}\\.gif",name)),"unknown or repeated backup resource")
        names.add(name);s=private(bundle/name).lstat();need(s.st_size==e["size"] and stat.S_ISREG(s.st_mode),"retained backup member changed")
        members.append((name,s.st_dev,s.st_ino,s.st_ctime_ns,s.st_mtime_ns,s.st_size));total+=s.st_size;rounded+=max(s.st_blocks*512,(s.st_size+65535)//65536*65536)
    need(backup.DB in names,"no retained standalone database")
    return {"id":key,"manifest":pin,"logical_bytes":total,"copy_ceiling_bytes":rounded+(1<<20),"members":len(entries),"members_stat_digest":digest(sorted(members)),
        "observation":"Sealed manifest and actual DB/media members, type, owner, mode and lengths; not a full restore or full content rehash."}
