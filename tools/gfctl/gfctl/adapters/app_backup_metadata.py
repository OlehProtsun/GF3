"""Metadata-only validation of committed GF3 app automatic backups, not payload/restore proof."""
from __future__ import annotations

import json
import os
import re
import stat

from gfctl.core.backup_fs import pairs
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import epoch, utc
from gfctl.adapters.monitor_sources import reading

DIRECTORY="backups"
MAX_DIRS=48
MAX_MANIFEST=65536
MAX_MEDIA=300
NAME=re.compile(r"SQLite-auto-([0-9]{8})-([0-9]{9})-[0-9a-f]{32}")
MEDIA=re.compile(r"[0-9a-f]{32}\.gif")
HASH=re.compile(r"[A-Fa-f0-9]{64}")


def need(ok):
    if not ok:raise Blocked("unverified app backup metadata")


def folder(path, *, dir_fd=None):
    return os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC|os.O_DIRECTORY,dir_fd=dir_fd)


def trust(s, dev, owner):
    return s.st_dev==dev and s.st_uid==owner and not s.st_mode&0o022


def expected_file(dir_fd, row, name, dev, owner):
    need(type(row) is dict and set(row)=={"name","size","sha256"} and row["name"]==name
         and type(row["size"]) is int and 0<=row["size"]<=2**53 and type(row["sha256"]) is str
         and HASH.fullmatch(row["sha256"]))
    s=os.stat(name,dir_fd=dir_fd,follow_symlinks=False)
    need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and trust(s,dev,owner) and s.st_size==row["size"])


def bundle(shelf, name, dev, owner, now):
    root=folder(name,dir_fd=shelf)
    try:
        need(trust(os.fstat(root),dev,owner))
        fd=os.open("backup-manifest.json",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=root)
        with os.fdopen(fd,"rb") as f:
            s=os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and trust(s,dev,owner) and 0<s.st_size<=MAX_MANIFEST)
            raw=f.read(MAX_MANIFEST+1)
            need(len(raw)<=MAX_MANIFEST)
        doc=json.loads(raw,object_pairs_hook=pairs)
        need(type(doc) is dict and set(doc)=={"version","database","media","mode","createdAtUtc"}
             and type(doc["version"]) is int and doc["version"]==1 and doc["mode"]=="referenced"
             and type(doc["createdAtUtc"]) is str and doc["createdAtUtc"].endswith("Z")
             and type(doc["media"]) is list and len(doc["media"])<=MAX_MEDIA)
        stamp=epoch(doc["createdAtUtc"])
        need(stamp is not None and 0<stamp<=now)
        expected_file(root,doc["database"],"SQLite.db",dev,owner)
        need(doc["database"]["size"]>=100)
        media=folder("communication-gifs",dir_fd=root)
        try:
            need(trust(os.fstat(media),dev,owner))
            names=set()
            for row in doc["media"]:
                k=row.get("name") if type(row) is dict else None
                need(type(k) is str and MEDIA.fullmatch(k) and k not in names)
                expected_file(media,row,k,dev,owner);names.add(k)
            with os.scandir(media) as actual:
                for entry in actual:
                    need(entry.name in names)
                    names.remove(entry.name)
            need(not names)
        finally:os.close(media)
        with os.scandir(root) as files:
            expected={"SQLite.db","backup-manifest.json","communication-gifs"}
            for entry in files:
                need(entry.name in expected);expected.remove(entry.name)
            need(not expected)
        return stamp
    finally:os.close(root)


def automatic_backup_signals(volume, now):
    """Report only metadata from the enrolled volume. No DB/media file is opened here."""
    if os.name!="posix":return {}
    root=folder(volume.path)
    try:
        r=os.fstat(root);dev,owner=r.st_dev,r.st_uid
        need((dev,r.st_ino)==(volume.identity["mount_device"],volume.identity["mount_inode"]))
        try:
            shelf=folder(DIRECTORY,dir_fd=root)
        except FileNotFoundError:
            return {"auto_backup_inventory":reading("empty",now),"auto_backup_count":reading(0,now)}
        try:
            need(trust(os.fstat(shelf),dev,owner))
            candidates=[];partial=False
            with os.scandir(shelf) as rows:
                for i,entry in enumerate(rows):
                    if i>=MAX_DIRS:return {"auto_backup_inventory":reading("partial",now)}
                    if NAME.fullmatch(entry.name):candidates.append(entry.name)
            good=[]
            for name in candidates:
                try:good.append(bundle(shelf,name,dev,owner,now))
                except (Blocked,OSError,ValueError,TypeError,KeyError,RecursionError):partial=True
            state="partial" if partial else "present" if good else "empty"
            v={"auto_backup_inventory":reading(state,now),"auto_backup_count":reading(len(good),now)}
            if good:
                newest=max(good)
                v.update(auto_backup_age_s=reading(round(now-newest,1),now),auto_backup_latest_at=reading(utc(newest),now))
            return v
        finally:os.close(shelf)
    finally:os.close(root)
