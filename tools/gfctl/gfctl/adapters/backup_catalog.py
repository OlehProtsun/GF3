"""Bounded immutable pages for old authenticated installed-backup entries. Never removes a backup.

A fixed per-ID locator is usable only when its segment digest is admitted by the atomically published
old/new head. An interruption may leave unreferenced private metadata; it never authorizes or silently
forgets any point. A head can cover over 7 years of hourly points before its explicit safe-stop bound.
"""
from __future__ import annotations
import hashlib,json,os,re
from pathlib import Path
from gfctl.core.backup_fs import private,mkdir,new_file,sync_dir,need
from gfctl.core.lab import read_private
BATCH=64
MAX_SEGMENTS=1024
MAX_HEAD_BYTES=240*1024 # leaves space under independent 256-KiB metadata-reader cap
MAX_SEG_BYTES=160*1024
ID=re.compile(r"gf-[a-f0-9]{32}")
SHA=re.compile(r"[a-f0-9]{64}")
def canon(v):return (json.dumps(v,allow_nan=False,sort_keys=True,ensure_ascii=True,separators=(",",":"))+"\n").encode()
def header(head):
    need(type(head.get('format')) is int and head.get('format') in (1,2) and (head['format']==2)==('catalog' in head),'unsupported or incomplete installed catalogue schema')
    c=head.get("catalog",{"version":1,"total_archived":0,"segments":{}})
    need(type(c) is dict and set(c)=={"version","total_archived","segments"} and type(c["version"]) is int and c["version"]==1 and type(c["segments"]) is dict and
         len(c["segments"])<=MAX_SEGMENTS and all(SHA.fullmatch(str(sha)) and type(n) is int and 1<=n<=BATCH for sha,n in c["segments"].items()) and
         type(c["total_archived"]) is int and c["total_archived"]==sum(c["segments"].values()),"invalid installed backup catalogue head")
    need(head['format']==1 or bool(c['segments']), 'empty segmented catalogue is not a valid format-2 head')
    return c
def owned_dir(p):
    return private(p,True) if os.path.lexists(p) else mkdir(p.parent,p.name)
def sealed(path,raw):
    if os.path.lexists(path):
        private(path);need(path.stat().st_size==len(raw) and path.read_bytes()==raw,"conflicting sealed catalogue object");return
    # Exclusive publication on the local private volume. A partial failure fails closed; no automatic overwrite or deletion.
    with new_file(path) as out:out.write(raw);out.flush();os.fsync(out.fileno())
    sync_dir(path.parent)
def reserve(head):
    c=header(head)
    need(len(c["segments"])<MAX_SEGMENTS or len(head["copies"])<BATCH*2-1,"installed catalogue reached its explicitly qualified bound; preserve and rotate offline")
def compact(work,head):
    c=header(head);copies=head["copies"];sources=head["sources"];current=head.get("latest_capture",{}).get("id")
    order=head.get("recent_capture_ids")
    if order is None:order=[k for k in sorted(copies) if k!=current]+([current] if current in copies else [])
    else:
        need(type(order) is list and len(set(order))==len(order) and set(order)<=set(copies) and set(copies)-set(order)<={current},"ambiguous recent capture order")
        order=list(order)+([current] if current in copies and current not in order else [])
    head["recent_capture_ids"]=order
    while len(copies)>2*BATCH or len(canon(head))>MAX_HEAD_BYTES:
        ids=[k for k in order if k!=current][:BATCH]
        need(ids and len(c["segments"])<MAX_SEGMENTS,"catalogue head cannot compact safely")
        need(all(ID.fullmatch(k) and SHA.fullmatch(str(copies[k])) and sources[k].get("host_id")==head["host_id"] and
                 sources[k].get("instance")==head["instance"] for k in ids),"unbound older source record")
        base=owned_dir(work/"installed-catalog");pages=owned_dir(base/"pages");loc=owned_dir(base/"locators")
        d={"version":1,"host_id":head["host_id"],"instance":head["instance"],"entries":{k:[copies[k],sources[k]] for k in ids}}
        raw=canon(d);need(len(raw)<=MAX_SEG_BYTES,"catalogue segment exceeds bounded input")
        sha=hashlib.sha256(raw).hexdigest();sealed(pages/(sha+".json"),raw)
        # Exact byte equality makes retrying a partially prepared but unpublished segment idempotent.
        for key in ids:
            leaf=owned_dir(loc/key[3:5]);sealed(leaf/(key+".json"),canon({"segment":sha,"id":key}))
        need(sha not in c["segments"],"segment already published; duplicate archived entry")
        c["segments"][sha]=len(ids);c["total_archived"]+=len(ids);head["catalog"]=c;head['format']=2
        for key in ids:del copies[key];del sources[key]
        order[:]=[k for k in order if k not in d['entries']]
    return head
def read_segment(work,head,sha):
    c=header(head);need(isinstance(sha,str) and sha in c["segments"],"unadmitted catalogue segment")
    p=private(work/"installed-catalog"/"pages"/(sha+".json"))
    need(0<p.stat().st_size<=MAX_SEG_BYTES,"oversized sealed segment");raw=p.read_bytes()
    need(hashlib.sha256(raw).hexdigest()==sha,"catalogue segment checksum mismatch");d=json.loads(raw)
    need(type(d) is dict and set(d)=={"version","host_id","instance","entries"} and d["version"]==1 and
         d["host_id"]==head["host_id"] and d["instance"]==head["instance"] and type(d["entries"]) is dict and len(d["entries"])==c["segments"][sha]
         and all(ID.fullmatch(k) and type(v) is list and len(v)==2 and SHA.fullmatch(str(v[0])) and type(v[1]) is dict and
                 v[1].get("host_id")==d["host_id"] and v[1].get("instance")==d["instance"] for k,v in d["entries"].items()),"foreign or malformed catalogue segment")
    return d["entries"]
def entry(work,head,key):
    need(isinstance(key,str) and ID.fullmatch(key),"unknown backup identifier")
    if key in head["copies"]:return head["copies"][key],head["sources"][key]
    need(header(head)["total_archived"]>0,"unknown backup from this enrolled GF3 lab")
    locator=work/"installed-catalog"/"locators"/key[3:5]/(key+".json")
    need(os.path.lexists(locator),"unknown backup from this enrolled GF3 lab")
    d=read_private(locator,limit=256);need(type(d) is dict and set(d)=={"segment","id"} and d["id"]==key,"invalid archived backup locator")
    entries=read_segment(work,head,d["segment"]);need(key in entries,"locator refers to foreign backup")
    return entries[key]
def page(work,head,number):
    c=header(head);segments=sorted(c["segments"])
    need(type(number) is int and 0<=number<=len(segments),"unknown backup history page")
    ids=sorted(head["copies"] if number==0 else read_segment(work,head,segments[number-1]))
    return {"source":"installed GF3 lab ledger; not a new verification","copies":ids,"page":number,
            "pages":len(segments)+1,"generation":head.get('generation'),"total":len(head["copies"])+c["total_archived"],"has_more":number<len(segments)}
