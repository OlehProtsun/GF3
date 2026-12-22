"""Read-only, bounded equality witness for image-only rollback; no DB writes, restores, migrations or SQL input."""
from contextlib import closing
import hashlib
import os
import re
import struct
import sqlite3
import time

from gfctl.adapters.single_host_backup import digest
from gfctl.core import backup as b, backup_fs as fs, migrations as ef
from gfctl.core.lab import Blocked


def need(v):
    if not v:
        raise Blocked("rollback data or SQLite schema cannot be proven unchanged")


def _frame(h, kind, value):
    h.update(kind + len(value).to_bytes(8,"big"))
    h.update(value)


def _node(p):
    st=p.lstat()
    return [st.st_dev,st.st_ino]


def _media(root, until):
    path=root/b.MEDIA
    fs.no_links(path)
    need(path.is_dir())
    names=b._media_names(path)
    need(len(names)<=8192)
    result={}
    for name in sorted(names):
        need(time.monotonic()<until)
        file=path/name
        before=fs.regular(file)
        n,sha=fs.digest_file(file)
        after=fs.regular(file)
        need(os.path.samestat(before,after) and before.st_mtime_ns==after.st_mtime_ns and n==before.st_size)
        result[name]=[n,sha,before.st_dev,before.st_ino]
    need(b._media_names(path)==names)
    return result


def proof(dbfile, *, frozen=False):
    until=time.monotonic()+120
    before=fs.regular(dbfile)
    need(0<before.st_size<=512<<20)
    for ext in ("-wal","-shm","-journal"):
        f=dbfile.with_name(dbfile.name+ext)
        if os.path.lexists(f): fs.regular(f)
    # A root reader must not create app-owned WAL/SHM sidecars. Immutable mode is only
    # allowed on a stopped, descriptor-drained writer with no uncheckpointed bytes.
    wal=dbfile.with_name(dbfile.name+"-wal"); shm=dbfile.with_name(dbfile.name+"-shm")
    journal=dbfile.with_name(dbfile.name+"-journal")
    need(not os.path.lexists(journal))
    with fs.reader(dbfile) as f: header=f.read(20)
    need(header[:16]==b"SQLite format 3\0" and header[18:20] in (b"\1\1",b"\2\2"))
    sealed=frozen and (not wal.exists() or fs.regular(wal).st_size==0)
    if header[18:20]==b"\2\2" and not sealed:
        need(wal.exists() and shm.exists() and fs.regular(shm).st_size>0)
    media=_media(dbfile.parent,until)
    tables={}
    with closing(b._db(dbfile,sealed=sealed)) as db:
        if hasattr(db,"setlimit"): db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,16<<20)
        initial=db.execute("PRAGMA data_version").fetchone()[0]
        db.execute("BEGIN")
        hist,refs=b._inspect(db)
        need(all(media.get(n,[None])[0]==size for n,size in refs.items()))
        schema=ef.schema_stamp(db)
        db_properties=[db.execute("PRAGMA "+k).fetchone()[0] for k in ("user_version","application_id","encoding","page_size","auto_vacuum")]
        db.set_progress_handler(lambda:int(time.monotonic()>until),10000)
        rows=db.execute("SELECT name,type,wr FROM pragma_table_list WHERE schema='main' ORDER BY name").fetchall()
        need(0<len(rows)<=4096)
        total=0
        for name,kind,without_rowid in rows:
            if name in {"sqlite_schema","sqlite_temp_schema"} or kind=="view": continue
            need(kind=="table" and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,126}",name))
            cols=db.execute("SELECT name,hidden FROM pragma_table_xinfo(?) ORDER BY cid",(name,)).fetchall()
            need(0<len(cols)<=1024 and all(hidden==0 and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,126}",col) for col,hidden in cols))
            h=hashlib.sha256(b"GF3-rollback-logical-table/1\0"); count=0
            # Stable physical table traversal (rowid or clustered PK for WITHOUT ROWID). A different
            # row order conservatively refuses; no cross-type concatenation or omitted duplicates.
            names={v.casefold() for v,_ in cols}
            alias=next((v for v in ("rowid","_rowid_","oid") if v not in names),None)
            need(without_rowid==1 or (without_rowid==0 and alias is not None))
            selection="*" if without_rowid else alias+",*"
            for row in db.execute('SELECT '+selection+' FROM "'+name+'" NOT INDEXED'):
                count+=1
                need(time.monotonic()<until and count<=10_000_000)
                _frame(h,b"R",len(row).to_bytes(4,"big"))
                for v in row:
                    if v is None: k,x=b"N",b""
                    elif type(v) is str: k,x=b"T",v.encode("utf-8")
                    elif type(v) is int: k,x=b"I",str(v).encode("ascii")
                    elif type(v) is float: k,x=b"F",struct.pack(">d",v)
                    else:
                        need(type(v) is bytes); k,x=b"B",v
                    total+=len(x)
                    need(len(x)<=16<<20 and total<=512<<20)
                    _frame(h,k,x)
            tables[name]=[count,h.hexdigest()]
        db.rollback()
        need(db.execute("PRAGMA data_version").fetchone()[0]==initial)
    after=fs.regular(dbfile)
    need(os.path.samestat(before,after) and media==_media(dbfile.parent,until))
    if sealed:
        need(before.st_mtime_ns==after.st_mtime_ns and before.st_ctime_ns==after.st_ctime_ns
             and not os.path.lexists(journal) and (not wal.exists() or fs.regular(wal).st_size==0))
    return {"schema":schema,"db_properties":db_properties,"history_sha256":digest(hist),"rows_sha256":digest(tables),
            "media_sha256":digest(media),"media_count":len(media),"db_inode":_node(dbfile),
            "volume_inode":_node(dbfile.parent),"media_inode":_node(dbfile.parent/b.MEDIA)}
