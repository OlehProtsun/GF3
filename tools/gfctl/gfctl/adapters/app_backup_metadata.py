"""Metadata-only validation of committed GF3 app automatic backups, not payload/restore proof."""
from __future__ import annotations

import json
import os
import re
import stat

from gfctl.core.backup_fs import pairs
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import (AUTO_BACKUP_HISTORY_ROWS, AUTO_BACKUP_MAX_DIRS, AUTO_BACKUP_MAX_GIF,
                                  AUTO_BACKUP_MAX_MEDIA, auto_backup_sort, epoch, utc)
from gfctl.adapters.monitor_sources import reading

DIRECTORY="backups"
MAX_DIRS=AUTO_BACKUP_MAX_DIRS
MAX_MANIFEST=65536
MAX_MEDIA=AUTO_BACKUP_MAX_MEDIA
STOCK_UTC=re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?Z")
NAME=re.compile(r"SQLite-auto-([0-9]{8})-([0-9]{9})-[0-9a-f]{32}")
MEDIA=re.compile(r"[0-9a-f]{32}\.gif")
HASH=re.compile(r"[A-Fa-f0-9]{64}")


def need(ok):
    if not ok:raise Blocked("unverified app backup metadata")


def folder(path, *, dir_fd=None):
    return os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC|os.O_DIRECTORY,dir_fd=dir_fd)


def trust(s, dev, owner):
    return s.st_dev==dev and s.st_uid==owner and not s.st_mode&0o022


def stat_mark(s):
    return (s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_ctime_ns,s.st_mtime_ns)


def still_at(held, name, parent, mark):
    return stat_mark(os.fstat(held))==stat_mark(os.stat(name,dir_fd=parent,follow_symlinks=False))==mark


def expected_file(dir_fd, row, name, dev, owner, *, minimum, maximum):
    need(type(row) is dict and set(row)=={"name","size","sha256"} and row["name"]==name
         and type(row["size"]) is int and minimum<=row["size"]<=maximum and type(row["sha256"]) is str
         and HASH.fullmatch(row["sha256"]))
    s=os.stat(name,dir_fd=dir_fd,follow_symlinks=False)
    need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and trust(s,dev,owner) and s.st_size==row["size"])
    return s.st_size


def bundle(shelf, name, dev, owner, now):
    root=folder(name,dir_fd=shelf)
    try:
        r=os.fstat(root)
        need(trust(r,dev,owner))
        root_mark=stat_mark(r)
        fd=os.open("backup-manifest.json",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=root)
        with os.fdopen(fd,"rb") as f:
            s=os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and trust(s,dev,owner) and 0<s.st_size<=MAX_MANIFEST)
            raw=f.read(MAX_MANIFEST+1)
            need(len(raw)==s.st_size and still_at(fd,"backup-manifest.json",root,stat_mark(s)))
        doc=json.loads(raw,object_pairs_hook=pairs)
        need(type(doc) is dict and set(doc)=={"version","database","media","mode","createdAtUtc"}
             and type(doc["version"]) is int and doc["version"]==1 and doc["mode"]=="referenced"
             and type(doc["createdAtUtc"]) is str and STOCK_UTC.fullmatch(doc["createdAtUtc"])
             and type(doc["media"]) is list and len(doc["media"])<=MAX_MEDIA)
        stamp=epoch(doc["createdAtUtc"])
        need(stamp is not None and 0<stamp<=now)
        db_bytes=expected_file(root,doc["database"],"SQLite.db",dev,owner,minimum=100,maximum=2**53)
        media=folder("communication-gifs",dir_fd=root)
        try:
            g=os.fstat(media)
            need(trust(g,dev,owner))
            gif_mark=stat_mark(g)
            names=set()
            gif_bytes=0
            previous=""
            for row in doc["media"]:
                k=row.get("name") if type(row) is dict else None
                need(type(k) is str and MEDIA.fullmatch(k) and k>previous)
                gif_bytes+=expected_file(media,row,k,dev,owner,minimum=1,maximum=AUTO_BACKUP_MAX_GIF)
                names.add(k)
                previous=k
            with os.scandir(media) as actual:
                for entry in actual:
                    need(entry.name in names)
                    names.remove(entry.name)
            need(not names and still_at(media,"communication-gifs",root,gif_mark))
        finally:os.close(media)
        with os.scandir(root) as files:
            expected={"SQLite.db","backup-manifest.json","communication-gifs"}
            for entry in files:
                need(entry.name in expected);expected.remove(entry.name)
            need(not expected and still_at(root,name,shelf,root_mark))
        return stamp,{"created_at":utc(stamp),"db_bytes":db_bytes,
                      "gif_count":len(doc["media"]),"gif_bytes":gif_bytes}
    finally:os.close(root)


def _backup_signals(now, good, *, partial):
    rows=sorted((row for _,row in good),key=auto_backup_sort,reverse=True)[:AUTO_BACKUP_HISTORY_ROWS]
    state="partial" if partial else "present" if good else "empty"
    out={"auto_backup_inventory":reading(state,now),
         "auto_backup_history":reading({"state":state,"retained_count":None if partial else len(good),"rows":rows},now)}
    if not partial:
        out["auto_backup_count"]=reading(len(good),now)
        if good:
            newest=max(stamp for stamp,_ in good)
            out.update(auto_backup_age_s=reading(round(now-newest,1),now),
                       auto_backup_latest_at=reading(utc(newest),now))
    return out


def automatic_backup_signals(volume, now):
    """Read only stock v1 metadata (no open/hash/SQLite calls on the DB or GIFs)."""
    if os.name!="posix":return {}
    root=folder(volume.path)
    try:
        r=os.fstat(root);dev,owner=r.st_dev,r.st_uid
        need((dev,r.st_ino)==(volume.identity["mount_device"],volume.identity["mount_inode"]))
        try:
            shelf=folder(DIRECTORY,dir_fd=root)
        except FileNotFoundError:
            return _backup_signals(now,[],partial=False)
        try:
            s=os.fstat(shelf)
            need(trust(s,dev,owner))
            candidates=[];partial=False
            with os.scandir(shelf) as rows:
                for i,entry in enumerate(rows):
                    if i>=MAX_DIRS:
                        return _backup_signals(now,[],partial=True)
                    if NAME.fullmatch(entry.name):
                        candidates.append(entry.name)
                    elif entry.name.startswith("SQLite-auto-"):
                        partial=True
            good=[]
            for name in candidates:
                try:good.append(bundle(shelf,name,dev,owner,now))
                except (Blocked,OSError,ValueError,TypeError,KeyError,RecursionError):partial=True
            try:
                unchanged=still_at(shelf,DIRECTORY,root,stat_mark(s))
            except OSError:
                unchanged=False
            # A changed shelf may contain older successful rows which already rotated
            # away. Don't present them as currently retained or claim a total.
            return _backup_signals(now,good if unchanged else [],partial=partial or not unchanged)
        finally:os.close(shelf)
    finally:os.close(root)
