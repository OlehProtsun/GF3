"""Receipt-first, restart-safe deletion of the explicitly selected, disposable analysis caches."""
from pathlib import Path
import hashlib,json,os,stat,struct,threading,time
from gfctl.contracts import canonical,digest
from gfctl.core.lab import Blocked,Recovery
from gfctl.core.storage_objects import need,OID,SID,mount_id,ordinary,hashfd
from gfctl.core.storage_scan import filesystem
SLOT=24576
class Receipt:
    def __init__(self,dirpath,op):
        need(SID.fullmatch(op),"bad cleanup operation");self.p=dirpath/(op+".op")
    def fd(self,flags):
        fd=os.open(self.p,flags|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,0o600);s=os.fstat(fd)
        if not ordinary(s):os.close(fd);raise Recovery("unsafe cleanup journal ownership or links")
        return fd
    def begin(self,value):
        fd=self.fd(os.O_CREAT|os.O_EXCL|os.O_RDWR)
        try:
            # Reserve both durable status pages before authorizing a single unlink.
            os.posix_fallocate(fd,0,2*SLOT);os.fsync(fd)
        finally:os.close(fd)
        d=os.open(self.p.parent,os.O_DIRECTORY|os.O_NOFOLLOW);os.fsync(d);os.close(d)
        value["sequence"]=0;self.put(value)
    def put(self,value):
        value["sequence"]+=1;b=canonical(value);need(0<len(b)<=SLOT-53,"bounded receipt overflow");buf=b"GFST1"+struct.pack(">QI",value["sequence"],len(b))+hashlib.sha256(b).digest()+b
        fd=self.fd(os.O_RDWR)
        try:
            off=SLOT*(value["sequence"]%2);done=0
            while done<len(buf):done+=os.pwrite(fd,buf[done:],off+done)
            os.fsync(fd)
        finally:os.close(fd)
    def read(self):
        fd=self.fd(os.O_RDONLY)
        try:
            values=[]
            for off in (0,SLOT):
                data=os.pread(fd,SLOT,off)
                if len(data)!=SLOT or data[:5]!=b"GFST1":continue
                seq,n=struct.unpack(">QI",data[5:17]);b=data[49:49+n]
                if not 0<n<=SLOT-53 or len(b)!=n or hashlib.sha256(b).digest()!=data[17:49]:continue
                v=json.loads(b);need(v.get("sequence")==seq,"receipt sequence differs");values.append((seq,v))
            need(values,"no validated preallocated cleanup journal page");return max(values,key=lambda x:x[0])[1]
        finally:os.close(fd)
def caller(d):return int(d["consent"]["actor"].removeprefix("uid-"))
def position(src,hold,op,item):
    """An existing name is not proof of the original inode; absence does not attribute removal."""
    key=item["id"];proof=item.get("private_before")
    if type(proof) is not dict or set(proof)!={"identity","mount_id","sha256"}:return "older-or-incomplete-identity-unverified"
    n=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
    def check(folder,name):
        try:fd=os.open(name,n,dir_fd=folder)
        except FileNotFoundError:return "absent"
        except OSError:return "present-unverified"
        try:
            a=os.fstat(fd);ident=proof["identity"]
            if not (ordinary(a) and [a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns]==[ident[0],ident[1],ident[2],ident[4]]
                    and proof["mount_id"]==mount_id(fd)==mount_id(folder) and hashfd(fd)==proof["sha256"]):
                return "present-unverified"
            return "original"
        except (OSError,ValueError,Blocked):return "present-unverified"
        finally:os.close(fd)
    a=check(src,key);b=check(hold,op+"-"+key)
    return "verified-original-in-private-hold" if (a,b)==("absent","original") else "verified-original-still-present" if (a,b)==("original","absent") else "absent-removal-not-attributed" if a==b=="absent" else "present-or-conflicting-identity-unverified"
class Cleanup:
    supported={"cleanup":"remove-exact-expired-gfctl-caches"}
    def __init__(self,storage,selection):
        self.st=storage;self.sel=selection;self.rows=None
    def available(self,name):
        need(name=="cleanup" and self.st.marker()["host_id"]=="lab-a","restoration target/source grants do not authorize cleanup")
    def observe(self):
        self.available("cleanup");need(type(self.sel) is dict and set(self.sel)=={"scan_id","ids"},"select explicitly from one completed scan")
        sid=self.sel["scan_id"];keys=self.st.confirm_options(sid,self.sel["ids"])
        cat=self.st.cat
        with cat.lock(),cat.dirs() as (src,hold):
            d=cat.read();self.rows=cat.resolve(d,keys,src)
            need(sum(r["identity"][2] for r in self.rows)<=64<<20,"per-plan read verification budget exceeded")
            need(not os.listdir(hold),"unresolved quarantine from prior interrupted operation; inspect")
            pre=filesystem(cat.objects);audit=filesystem(cat.receipts)
            need(pre and audit and pre["id"]==audit["id"] and audit["available_bytes"]>=2<<20 and audit["free_inodes"]>=32,
                 "insufficient shared audit filesystem bytes or inodes; no cleanup plan/apply admitted")
            self.base={"generation":d["generation"],"current":d["current"],"selection_digest":digest(self.rows),
                   "filesystem":filesystem(cat.objects)["id"],"guard":self.st.guard(),"boot":self.st.boot}
            return self.base
    def target(self,action,marker):
        rows=self.rows;need(action=="cleanup" and rows,"no selected reviewed objects")
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"storage","environment":"lab","state":self.supported[action],"scan_id":self.sel["scan_id"],
          "count":len(rows),"ids":[r["id"] for r in rows],"objects":[{"id":r["id"],"label":"expired analysis cache "+r["id"][-8:],"allocated_bytes":r["identity"][5]*512,
           "logical_bytes":r["identity"][2],"created_epoch":r["created"],"expires_epoch":r["expires"],"reason":"Finalized and replaced by another completed scan; no reference remains.","recoverable":True} for r in rows],
          "estimated_bytes":sum(r["identity"][5]*512 for r in rows),"filesystem":self.base["filesystem"],"skips":"Everything not explicitly enumerated is outside this plan."}
    def preconditions(self):return {"source":"installed storage provenance ledger and exact inode/mount/content proof","max_selected":16,"boot":self.st.boot}
    def risks(self):return ["Already removed cache bytes cannot be undeleted. They can be reconstructed by a new analysis.",
        "Actual free-space change may differ because other writers, snapshots, deduplication or still-open handles retain blocks. No data, Docker, backup, rollback, package, media or log is eligible."]
    def execute_approved(self,doc,op,progress):
        st=self.st;cat=st.cat;keys=doc["target"]["ids"];uid=caller(doc);rj=Receipt(cat.receipts,op);event=threading.Event()
        with st.mutex:st.op_cancel[op]=(uid,event)
        try:
            with cat.lock(),cat.dirs() as (src,hold):
                # The service already holds shared legacy + all four v2 locks; re-admit the entire frozen set before the first irreversible step.
                d=cat.read();rows=cat.resolve(d,keys,src)
                need(d["generation"]==doc["current"]["generation"] and d["current"]==doc["current"]["current"] and digest(rows)==doc["current"]["selection_digest"] and
                     not os.listdir(hold) and st.guard()==doc["current"]["guard"],"source, references, protected state or exact accepted set changed before cleanup")
                pre=filesystem(cat.objects);jfs=filesystem(cat.receipts)
                need(pre and jfs and pre["id"]==jfs["id"]==doc["target"]["filesystem"] and jfs["available_bytes"]>=2<<20 and jfs["free_inodes"]>=32,
                     "cannot reserve durable cleanup journal and inode headroom")
                r={"schema_version":1,"kind":"StorageResult","receipt_version":2,"operation_id":op,"actor":uid,"plan_digest":digest(doc),"host_id":doc["host_id"],"instance":doc["target"]["instance"],"environment":"lab",
                   "state":"running","before":pre,"after":None,"estimated_bytes":doc["target"]["estimated_bytes"],
                   "objects":[{"id":row["id"],"state":"pending","reason":"awaiting exact-object revalidation",
                              "private_before":{k:row[k] for k in ("identity","mount_id","sha256")}} for row in rows],"checks_before":doc["current"]["guard"],"checks_after":None,"completed":False}
                rj.begin(r);progress("storage-journal-reserved",{"selected":len(keys),"filesystem":pre["id"]})
                for i,row in enumerate(rows):
                    if event.is_set():
                        for x in r["objects"][i:]:x.update(state="skipped",reason="operator cancellation")
                        break
                    r["objects"][i].update(state="intent",reason="durable intent, no deletion success claimed");rj.put(r)
                    try:
                        cat.exact(d,row["id"],src,rehash=True);cat.remove_one(src,hold,op,row)
                    except (OSError,ValueError,Blocked,Recovery):
                        r["objects"][i].update(state="uncertain",reason="identity, reference or durable readback changed; no retry")
                        for x in r["objects"][i+1:]:x.update(state="skipped",reason="stopped after first uncertainty")
                        r["state"]="recovery-required";rj.put(r);raise Recovery("inspect per-object cleanup state")
                    del d["items"][row["id"]];d["generation"]+=1;cat.save(d)
                    r["objects"][i].update(state="deleted",reason="removed exact verified, superseded private cache");rj.put(r)
                    progress("storage-object-completed",{"id":row["id"],"allocated_bytes":row["identity"][5]*512})
                r["after"]=filesystem(cat.objects);r["free_delta_bytes"]=r["after"]["available_bytes"]-pre["available_bytes"]
                r["inode_delta"]=r["after"]["free_inodes"]-pre["free_inodes"]
                try:r["checks_after"]=st.guard()
                except Exception:
                    r.update(state="recovery-required",reason="Post-check evidence unavailable; measured effects retained, no replay.");rj.put(r);raise Recovery("post-check evidence unavailable")
                if r["checks_after"]!=r["checks_before"]:
                    r.update(state="recovery-required",reason="Protected state observations changed; inspect measured effects, no replay.");rj.put(r);raise Recovery("protected-state observations changed")
                r["state"]="cancelled" if event.is_set() else "complete";r["completed"]=True
                r["measurement"]="statvfs available blocks/inodes on the same filesystem; includes the preallocated audit, concurrent writes and open file descriptors. Same-disk moves are not counted as deletion."
                rj.put(r)
                return {"storage_result":op,"deleted":sum(x["state"]=="deleted" for x in r["objects"]),"skipped":sum(x["state"]=="skipped" for x in r["objects"]),
                       "free_delta_bytes":r["free_delta_bytes"],"backup":r["checks_after"]["backup"],"health":True,"rollback_available":None if r["checks_after"]["rollback_images"] is None else r["checks_after"]["rollback_images"]=="present"}
        finally:
            with st.mutex:st.op_cancel.pop(op,None)
    def reconcile(self,op,target):
        try:
            r=Receipt(self.st.cat.receipts,op).read();need(r["completed"] is True and [x["id"] for x in r["objects"]]==target["ids"],"cleanup interrupted")
            with self.st.cat.lock(),self.st.cat.dirs() as (src,hold):
                if os.listdir(hold):return False
                d=self.st.cat.read()
                return all(position(src,hold,op,x)=="absent-removal-not-attributed" and x["id"] not in d["items"] if x["state"]=="deleted"
                  else x["state"]=="skipped" and position(src,hold,op,x)=="verified-original-still-present" and x["id"] in d["items"] for x in r["objects"])
        except (OSError,ValueError,Blocked,Recovery):return False
def result(st,uid,op):
    marker=st.marker();need(type(op) is str and SID.fullmatch(op),"invalid cleanup operation")
    from gfctl.core import journal,op_pages
    with journal.connect(st.root) as db:
        known=op_pages.resolve(db,op,"uid-"+str(uid));need(known is not None,"unknown private operation")
        op=known;first=json.loads(db.execute("SELECT body FROM events WHERE op=? ORDER BY seq LIMIT 1",(op,)).fetchone()[0]);head=op_pages.show(db,op)
    base=first["result"];target=base["target"]
    need(base.get("action")=="cleanup" and target["host_id"]==marker["host_id"] and target["instance"]==marker["instance"],"different operation or enrolled instance")
    try:r=Receipt(st.cat.receipts,op).read()
    except FileNotFoundError:
        # No detailed journal ever means no positive deletion receipt. Distinguish a known refusal from an unknown interruption.
        phase=head["state"];state="no-effect" if phase=="FAILED_NO_EFFECT" else "accepted" if phase=="ACCEPTED" else "running" if phase=="RUNNING" else "recovery-required"
        return {"schema_version":1,"kind":"StorageResult","operation_id":op,"actor":uid,"plan_digest":base["plan_digest"],"host_id":marker["host_id"],"environment":"lab",
             "state":state,"completed":state=="no-effect","estimated_bytes":target["estimated_bytes"],"free_delta_bytes":None,"inode_delta":None,"replay_allowed":False,
             "objects":[{"id":key,"state":"skipped" if state=="no-effect" else "unverified","reason":"No per-object durable result. Do not retry the effect."} for key in target["ids"]]}
    need(r["actor"]==uid and r["host_id"]==marker["host_id"] and r.get("instance")==marker["instance"] and r["operation_id"]==op and r["plan_digest"]==base["plan_digest"],"receipt does not bind this peer and operation")
    if not r["completed"]:
        with st.mutex:active=op in st.op_cancel
        if not active:
            # Restart never calls unlink. Show what can actually be observed, not an invented success.
            with st.cat.lock(),st.cat.dirs() as (src,hold):
                for x in r["objects"]:x["readback"]=position(src,hold,op,x)
            r["state"]="recovery-required";r["replay_allowed"]=False
    for x in r["objects"]:x.pop("private_before",None)
    return r
