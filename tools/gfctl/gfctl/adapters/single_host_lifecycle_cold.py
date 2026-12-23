"""Fresh readback of a *stopped* local GF3 volume; SQLite never opens the original.

Hash stable, kernel read-only bytes; use a 0700, bounded private tmpfs copy for
SQLite and WAL recovery.  Only fixed app files are copied.  No repair, migration,
checkpoint, journal removal, or restore on the source volume. Scratch is not a
backup or a production admission. Callers must also prove the exact stopped
container/socket/network/release and the preceding durable v2 Stop receipt.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import time

from gfctl.adapters import single_host_lifecycle_workload as w
from gfctl.core import backup as backup, backup_fs as fs, migrations as ef

MAX_SQLITE = 128 << 20
MAX_MEDIA = 256 << 20
MAX_FILES = 4096
MAX_CHUNK = 1 << 20
RESERVE = 32 << 20
SCRATCH = Path("/run")


def need(ok):
    w.need(ok, "stopped GF3 data, WAL, private capacity or exclusive access was not verified")


def stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode, st.st_uid


def directory(path):
    s=path.lstat()
    need(stat.S_ISDIR(s.st_mode) and not s.st_mode & 0o022)
    return s.st_dev,s.st_ino


def source_view(data, ro):
    w._fixed_ro_receipt(data,ro)
    for p in (data,ro):
        directory(p)
        for parent in p.parents:
            directory(parent)
            need(parent.lstat().st_uid==0)
    need(os.statvfs(ro).f_flag & os.ST_RDONLY and directory(data)==directory(ro))
    nodes=w._data_nodes(data)
    need(w._data_nodes(ro)==nodes)
    paths={name: stamp(fs.regular(ro/name)) for name in nodes}
    need(sum(v[2] for v in paths.values())<=MAX_SQLITE and paths[w.DB][2]>=100)
    media=ro/backup.MEDIA
    nmedia=0
    # Inspect only the managed GIF directory. Do not follow links or enumerate
    # unrelated volume content, and bound the count before accumulating it.
    if os.path.lexists(media):
        directory(media)
        need(os.statvfs(media).f_flag & os.ST_RDONLY and directory(data/backup.MEDIA)==directory(media))
        with os.scandir(media) as entries:
            for e in entries:
                need(nmedia<MAX_FILES and backup.GIF.fullmatch(e.name))
                name=backup.MEDIA+"/"+e.name
                s=fs.regular(ro/name)
                need(0<s.st_size<=backup.MAX_MEDIA)
                paths[name]=stamp(s);nmedia+=1
    need(sum(v[2] for k,v in paths.items() if k.startswith(backup.MEDIA+"/"))<=MAX_MEDIA)
    for name,val in paths.items():
        need(stamp(fs.regular(data/name))==val and os.statvfs(ro/name).f_flag & os.ST_RDONLY)
    return paths


def no_holders(nodes, until):
    """Inspect all visible kernel FDs and maps twice (caller brackets the copy).
    An unreadable or still-live changing PID fails closed. No process memory or
    environment is read. An empty set is different from an unavailable scan.
    """
    w._host_kernel_views()
    remaining=w.MAX_FDS
    for p in w._bounded(w.PROC,w.MAX_PIDS,w.PID):
        need(time.monotonic()<until)
        proc=w.PROC/p
        try:
            start=w._proc_start(proc)
            fd,_,remaining=w._open_users(proc,nodes,remaining,until)
            need(not fd)
            mapped,_=w._map_nodes(w._at(proc/"maps",w.MAX_MAPS),nodes)
            need(not mapped and start==w._proc_start(proc))
        except (FileNotFoundError,ProcessLookupError):
            need(not proc.exists())


def copy_hash(path, meta, until, output=None):
    seen=0;h=hashlib.sha256()
    with fs.reader(path) as src:
        need(stamp(os.fstat(src.fileno()))==meta)
        while True:
            need(time.monotonic()<until)
            part=src.read(min(MAX_CHUNK,meta[2]+1-seen))
            if not part: break
            seen+=len(part);need(seen<=meta[2]);h.update(part)
            if output is not None:output.write(part)
        need(seen==meta[2] and stamp(os.fstat(src.fileno()))==stamp(fs.regular(path))==meta)
    return h.hexdigest()


def scratch_budget(size, *, root):
    d=root.lstat()
    need(stat.S_ISDIR(d.st_mode) and d.st_uid==0 and not d.st_mode & 0o022 and 0<size<=MAX_SQLITE)
    rows=[]
    for line in w._at(w.PROC/"self/mountinfo",4<<20).splitlines():
        details,sep,kind=line.partition(b" - "); cols=details.split()
        if sep and len(cols)>=6 and cols[4]==os.fsencode(root): rows.append(kind.split()[0])
    need(rows==[b"tmpfs"])
    free=os.statvfs(root)
    # Room for a growing private main copy/checkpoint and small transient SHM.
    need(free.f_bavail*free.f_frsize>=2*size+RESERVE)
    mem=w._at(w.PROC/"meminfo",1<<16).splitlines()
    avail=[line.split() for line in mem if line.startswith(b"MemAvailable:")]
    need(len(avail)==1 and len(avail[0])==3 and avail[0][1].isdigit() and avail[0][2]==b"kB"
         and int(avail[0][1])*1024>=2*size+RESERVE*2)


def _cold_database(copy, wal_size, files, until):
    # This file is the freshly made private copy, never the source. Rebuild SHM
    # from WAL. If SQLite ignores any nonempty tail, do not claim a clean stop.
    with fs.reader(copy) as f:header=f.read(100)
    need(len(header)==100 and header[:16]==b"SQLite format 3\0" and header[18:20] in (b"\1\1",b"\2\2"))
    if wal_size:
        with fs.reader(copy.with_name(w.DB+"-wal")) as f:
            wal=f.read(32)
            page=int.from_bytes(wal[8:12],"big")
            need(header[18:20]==b"\2\2" and len(wal)==32 and int.from_bytes(wal[:4],"big") in (0x377f0682,0x377f0683)
                 and 512<=page<=65536 and page & (page-1)==0 and wal_size>=32+page+24 and (wal_size-32)%(page+24)==0)
            frames=(wal_size-32)//(page+24)
            f.seek(32+(frames-1)*(page+24))
            last=f.read(24)
            need(len(last)==24 and int.from_bytes(last[4:8],"big")>0)
    with closing(sqlite3.connect(copy.as_uri()+"?mode=rw",uri=True,timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,16<<20)
        db.set_progress_handler(lambda:int(time.monotonic()>=until),1000)
        if wal_size:
            # SQLite itself validates WAL salts/checksums. Requiring every frame
            # rules out an ignored/unreadable WAL or unconfirmed trailing writes.
            need(db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()==(0,frames,frames))
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        need(not ef.doctor_lock(db)["blocking"])
        count=db.execute('SELECT COUNT(*) FROM "__EFMigrationsHistory"').fetchone()[0]
        need(type(count) is int and 0<count<=4096)
        history,refs=backup._inspect(db,deadline=until)
        need(0<len(history)<=4096 and all(files.get(backup.MEDIA+"/"+k,(None,))[0]==size for k,size in refs.items()))
        need(time.monotonic()<until)
        db.set_progress_handler(lambda:int(time.monotonic()>=until),1000)
        schema=ef.schema_stamp(db)
    return ef.history_stamp([row[0] for row in history]),schema


def inspect(data,ro,until,*,root=SCRATCH):
    paths=source_view(data,ro)
    nodes={(os.major(v[0]),os.minor(v[0]),v[1]) for v in paths.values()}
    no_holders(nodes,until)
    size=sum(v[2] for k,v in paths.items() if k in w.DB_FILES)
    scratch_budget(size,root=root)
    hashes={}
    with tempfile.TemporaryDirectory(prefix=".gfctl-lifecycle-",dir=root) as scratch:
        dest=fs.private(Path(scratch),True)
        for name,val in sorted(paths.items()):
            # SHM is deliberately not copied; derive a fresh index from the WAL.
            if name in (w.DB,w.DB+"-wal"):
                with fs.new_file(dest/name) as target:
                    h=copy_hash(ro/name,val,until,target)
            else: h=copy_hash(ro/name,val,until)
            hashes[name]=(val[2],h,*val[:2],*val[3:])
        history,schema=_cold_database(dest/w.DB,paths.get(w.DB+"-wal",(0,0,0))[2],hashes,until)
    need(paths==source_view(data,ro))
    no_holders(nodes,until)
    need(paths==source_view(data,ro) and time.monotonic()<until)
    return history,schema,w.native.digest({"kind":"gfctl-v2-drained-local-volume/1",
        "directory":directory(ro),"media_directory":directory(ro/backup.MEDIA) if (ro/backup.MEDIA).exists() else None,
        "files":hashes,"history":history,"schema":schema})
