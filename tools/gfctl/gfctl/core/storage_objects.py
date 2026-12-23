"""Private, provenance-bound gfctl analysis-cache objects. There is NO path-based cleanup API."""
from contextlib import contextmanager, closing
import ctypes, errno, hashlib, json, os, re, secrets, stat, time
from pathlib import Path
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private
from gfctl.core.locks import file_lock
OID=re.compile(r"gfart-[0-9a-f]{32}\Z")
SID=re.compile(r"[0-9a-f]{32}\Z")
MAX_OBJECT=32<<20
class EvidenceUnavailable(Blocked):
    labels={"fresh-workload-health":"a fresh independent GF3 and proxy health observation",
            "sealed-backup-members":"the enrolled latest sealed backup and its DB/media members",
            "signed-local-images":"the signed active/rollback image inventory on the installed host"}
    def __init__(self,reason_code):
        self.reason_code=reason_code;super().__init__("Storage action blocked: could not verify "+self.labels[reason_code]+". No new cleanup is authorized.")
def required_source(kind,read):
    try:return read()
    except Recovery:raise
    except (Blocked,ValueError,FileNotFoundError,PermissionError,ConnectionRefusedError,ConnectionResetError,TimeoutError) as e:
        raise EvidenceUnavailable(kind) from e
def need(test,why):
    if not test:raise Blocked(why)
def mount_id(fd):
    for line in Path("/proc/self/fdinfo",str(fd)).read_text().splitlines():
        if line.startswith("mnt_id:"):
            n=int(line.split()[1]);need(n>0,"unknown mount identity");return n
    raise Blocked("no Linux mount identity")
def ident(s):return [s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns,s.st_blocks]
def fdlockdir(parent,name=None):
    if name is None:return os.open(parent,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
    return os.open(name,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC,dir_fd=parent)
def safe_dir(fd):
    s=os.fstat(fd);need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and s.st_mode&0o077==0,"cache namespace is not worker-private")
def ordinary(s):
    return stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==os.geteuid() and not s.st_mode&0o077
def hashfd(fd):
    s=os.fstat(fd);need(ordinary(s) and 0<=s.st_size<=MAX_OBJECT,"cache object outside validation bounds")
    dig=hashlib.sha256();pos=0
    while pos<s.st_size:
        b=os.pread(fd,min(65536,s.st_size-pos),pos);need(bool(b),"short cache file")
        pos+=len(b);dig.update(b)
    need(ident(os.fstat(fd))==ident(s),"cache changed during validation");return dig.hexdigest()
def rename_exclusive(srcdir,old,dstdir,new):
    libc=ctypes.CDLL(None,use_errno=True);fn=getattr(libc,"renameat2",None)
    need(fn is not None,"safe atomic no-replacement rename unavailable")
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint);fn.restype=ctypes.c_int
    if fn(srcdir,old.encode("ascii"),dstdir,new.encode("ascii"),1)!=0:raise OSError(ctypes.get_errno(),"private cache transfer refused")
class Catalog:
    def __init__(self,root):
        self.root=Path(root);self.home=self.root/"storage-v1";self.objects=self.home/"objects";self.hold=self.home/"hold";self.receipts=self.home/"receipts"
    def prepare(self):
        private_path(self.root,directory=True)
        for p in (self.home,self.objects,self.hold,self.receipts):
            try:p.mkdir(mode=0o700)
            except FileExistsError:pass
            private_path(p,directory=True)
    @contextmanager
    def lock(self):
        self.prepare()
        with file_lock(self.home/"catalog.lock"):yield
    def read(self):
        p=self.home/"provenance.json"
        if not os.path.lexists(p):return {"version":1,"current":None,"generation":0,"items":{}}
        d=read_private(p,limit=196608)
        need(type(d) is dict and set(d)=={"version","current","generation","items"} and d["version"]==1 and type(d["items"]) is dict and len(d["items"])<=256,"unknown storage provenance")
        return d
    def save(self,d):atomic_json(self.home/"provenance.json",d)
    @contextmanager
    def dirs(self):
        private_path(self.home,directory=True)
        h=fdlockdir(self.home);src=dst=None
        try:
            safe_dir(h);src=fdlockdir(h,"objects");dst=fdlockdir(h,"hold");safe_dir(src);safe_dir(dst)
            need(mount_id(h)==mount_id(src)==mount_id(dst),"unexpected cache mount or bind boundary")
            yield src,dst
        finally:
            for x in (dst,src,h):
                if x is not None:os.close(x)
    def publish(self,scan,chunks,ttl=86400):
        """Only the gfctl producer calls this. No socket verb can register a path or arbitrary object.
        Superseding a cache removes its sole catalog reference, independently of age."""
        need(SID.fullmatch(scan) and type(ttl) is int and 0<=ttl<=31*86400,"invalid internal cache generation")
        with self.lock(),self.dirs() as (src,hold):
            d=self.read();need(len(d["items"])<256,"unreviewed retained cache limit reached")
            key="gfart-"+secrets.token_hex(16);fd=os.open(key,os.O_CREAT|os.O_EXCL|os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW,0o600,dir_fd=src)
            try:
                n=0
                for b in chunks:
                    need(type(b) is bytes and n+len(b)<=MAX_OBJECT,"cache payload too large");n+=len(b);pos=0
                    while pos<len(b):pos+=os.write(fd,b[pos:])
                os.fsync(fd);s=os.fstat(fd);dig=hashfd(fd);mnt=mount_id(fd);need(mnt==mount_id(src),"foreign file mount")
            finally:os.close(fd)
            os.fsync(src);now=int(time.time())
            d["items"][key]={"id":key,"origin":"gfctl-storage-analysis-cache-v1","generator":"bounded-scan","producer":scan,"completed":True,"expires":now+ttl,"created":now,"identity":ident(s),"mount_id":mnt,"sha256":dig}
            d.update(current=key,generation=d["generation"]+1);self.save(d)
            return key
    def exact(self,items,key,src,*,rehash):
        row=items["items"].get(key);need(OID.fullmatch(key) and isinstance(row,dict) and row.get("id")==key and row.get("origin")=="gfctl-storage-analysis-cache-v1"
            and row.get("generator")=="bounded-scan" and row.get("completed") is True and SID.fullmatch(row.get("producer","")),"no verified producer")
        fd=os.open(key,os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=src)
        try:
            s=os.fstat(fd);need(ordinary(s) and ident(s)==row["identity"] and row["mount_id"]==mount_id(fd)==mount_id(src),"changed cache identity, mode, owner, hardlink or mount")
            if rehash:need(hashfd(fd)==row["sha256"],"changed cache content")
        finally:os.close(fd)
        return row
    def inspect(self):
        if not self.home.exists():return []
        with self.lock(),self.dirs() as (src,hold):
            return self.inspect_locked(self.read(),src)

    def inspect_locked(self,d,src,*,registered_limit=128):
        """Read through an already validated catalog directory descriptor; never provision/relock it here."""
        need(type(registered_limit) is int and 1<=registered_limit<=256,"bounded catalog inventory required")
        out=[]; now=int(time.time())
        for key in sorted(d["items"])[:registered_limit]:
            ok=False;reason="Unknown object: unavailable or identity changed."
            sz=alloc=age=None
            safe_id=key if OID.fullmatch(key) else "view-invalid-"+hashlib.sha256(key.encode("utf-8","surrogatepass")).hexdigest()[:10]
            try:
                row=self.exact(d,key,src,rehash=False)
                need(type(row["created"]) is type(row["expires"]) is int and 0<row["created"]<=now
                     and row["created"]<=row["expires"]<=row["created"]+31*86400,"invalid cache retention")
                ok=key!=d["current"] and row["expires"]<=now
                reason="Completed, expired, superseded private analysis cache; no active reference." if ok else "Still current or within its retention period."
                x=row["identity"];sz=x[2];alloc=512*x[5];age=now-row["created"]
            except (KeyError,ValueError,TypeError,Blocked,OSError):pass
            out.append({"id":safe_id,"label":"gfctl analysis cache "+safe_id[-8:],"category":"gfctl-temp","source":"worker-provenance",
                "status":"recommended" if ok else "protected" if age is not None else "unknown","reason":reason,
                "logical_bytes":sz,"allocated_bytes":alloc,"age_seconds":age,"recoverable":ok,"selectable":ok})
        # Unknown files left by failed publication, hardlinks or external tooling never acquire ownership from their location.
        with os.scandir(src) as entries:
            for i,entry in enumerate(entries):
                if i>=128:break
                if entry.name in d["items"]:continue
                try:
                    s=entry.stat(follow_symlinks=False);tok="view-private-"+hashlib.sha256(str((s.st_dev,s.st_ino)).encode("ascii")).hexdigest()[:10]
                    out.append({"id":tok,"category":"gfctl-temp","label":"Unregistered private entry / "+tok[-8:],"source":"metadata-only",
                      "status":"unknown","reason":"No authenticated completed producer record. Never selectable, regardless of age or location.",
                      "allocated_bytes":s.st_blocks*512 if stat.S_ISREG(s.st_mode) else None,"logical_bytes":s.st_size if stat.S_ISREG(s.st_mode) else None,
                      "age_seconds":None,"recoverable":False,"selectable":False})
                except OSError:pass
        return out
    def resolve(self,d,keys,src):
        need(type(keys) is list and 1<=len(keys)<=16 and keys==sorted(set(keys)) and all(type(k) is str and OID.fullmatch(k) for k in keys),"review 1 to 16 distinct exact gfctl object IDs")
        rows=[self.exact(d,k,src,rehash=False) for k in keys]
        need(sum(r["identity"][2] for r in rows)<=32<<20,"per-plan content verification byte limit exceeded")
        need(all(r["id"]!=d["current"] and r["expires"]<=time.time() for r in rows),"cache is still referenced or retained")
        return [self.exact(d,k,src,rehash=True) for k in keys]
    def remove_one(self,src,hold,op,row,*,before_unlink=None):
        key=row["id"];need(SID.fullmatch(op) and OID.fullmatch(key),"invalid private token")
        token=op+"-"+key;old=os.open(key,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=src)
        staged=False
        try:
            st=os.fstat(old);need(ordinary(st) and ident(st)==row["identity"] and row["mount_id"]==mount_id(old) and hashfd(old)==row["sha256"],"selected object changed")
            rename_exclusive(src,key,hold,token);staged=True
            # Rename can change ctime: the still-open original descriptor must match the private link exactly.
            claimed=os.stat(token,dir_fd=hold,follow_symlinks=False);future=os.fstat(old)
            if not (ordinary(claimed) and (claimed.st_dev,claimed.st_ino,claimed.st_size,claimed.st_mtime_ns)==(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)
                    and (future.st_dev,future.st_ino)==(claimed.st_dev,claimed.st_ino) and hashfd(old)==row["sha256"]):
                try:rename_exclusive(hold,token,src,key);staged=False
                except OSError:pass
                raise Recovery("object changed at atomic transfer; nothing unverified was deleted")
            os.fsync(src);os.fsync(hold)
            # hold is mode 0700, dedicated service UID only; the catalog lock serializes every cooperating writer.
            if before_unlink is not None:
                # The separate managed adapter may require a final protection
                # check after quarantine but before the irreversible unlink.
                before_unlink()
                need(ident(os.fstat(old))==ident(future) and
                     os.path.samestat(future,os.stat(token,dir_fd=hold,follow_symlinks=False)),
                     "claimed cache changed at the protection boundary")
            os.unlink(token,dir_fd=hold);staged=False;os.fsync(hold)
        finally:os.close(old)
